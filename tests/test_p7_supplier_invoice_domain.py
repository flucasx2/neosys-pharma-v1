from decimal import Decimal
import unittest

from neosys_pharma.domain.facture_fournisseur import ecarts_ligne_facture, empreinte_contenu, valider_montants


class SupplierInvoiceReconciliationTests(unittest.TestCase):
    def test_paid_and_free_quantities_remain_distinct(self):
        result = ecarts_ligne_facture(
            commande_payante=10, commande_gratuite=2, prix_commande=Decimal("12.50"),
            devise_commande="USD", base_commande="HT", facture_payante=8,
            facture_gratuite=2, prix_facture=Decimal("12.50"), devise_facture="USD",
            base_facture="HT", recu_accepte_payant=8, recu_accepte_gratuit=2,
        )
        self.assertEqual((), result)

    def test_invoice_can_precede_partial_receipt_but_discrepancy_is_visible(self):
        result = ecarts_ligne_facture(
            commande_payante=10, commande_gratuite=0, prix_commande=Decimal("5"),
            devise_commande="XAF", base_commande="HT", facture_payante=10,
            facture_gratuite=0, prix_facture=Decimal("5"), devise_facture="XAF",
            base_facture="HT", recu_accepte_payant=4, recu_accepte_gratuit=0,
        )
        self.assertEqual("QUANTITE_PAYANTE_NON_ENCORE_RECUE", result[0].code)
        self.assertTrue(result[0].explicable)

    def test_invoice_quantity_over_order_is_reported_not_rewritten(self):
        result = ecarts_ligne_facture(
            commande_payante=4, commande_gratuite=1, prix_commande=None,
            devise_commande="XAF", base_commande=None, facture_payante=5,
            facture_gratuite=2, prix_facture=None, devise_facture="XAF",
            base_facture="NON_PRECISEE",
        )
        self.assertEqual({"QUANTITE_PAYANTE_SUPERIEURE_COMMANDE", "QUANTITE_GRATUITE_SUPERIEURE_COMMANDE"}, {item.code for item in result})

    def test_price_is_not_compared_across_currencies_or_tax_bases(self):
        result = ecarts_ligne_facture(
            commande_payante=1, commande_gratuite=0, prix_commande=Decimal("2"),
            devise_commande="USD", base_commande="HT", facture_payante=1,
            facture_gratuite=0, prix_facture=Decimal("3"), devise_facture="XAF",
            base_facture="TTC",
        )
        self.assertEqual(["PRIX_NON_COMPARABLE"], [item.code for item in result])

    def test_comparable_price_variance_is_explicit(self):
        result = ecarts_ligne_facture(
            commande_payante=1, commande_gratuite=0, prix_commande=Decimal("2"),
            devise_commande="USD", base_commande="HT", facture_payante=1,
            facture_gratuite=0, prix_facture=Decimal("2.25"), devise_facture="USD",
            base_facture="HT",
        )
        self.assertEqual("PRIX_UNITAIRE_DIFFERENT", result[0].code)

    def test_invalid_quantity_and_negative_amount_are_rejected(self):
        with self.assertRaises(ValueError):
            ecarts_ligne_facture(commande_payante=-1, commande_gratuite=0,
                prix_commande=None, devise_commande=None, base_commande=None,
                facture_payante=1, facture_gratuite=0, prix_facture=None,
                devise_facture="XAF", base_facture="NON_PRECISEE")
        with self.assertRaises(ValueError):
            valider_montants(montant_ht=Decimal("-1"), montant_taxes=None,
                             montant_ttc=None, base_fiscale="HT")

    def test_no_tax_or_total_is_inferred(self):
        valider_montants(montant_ht=Decimal("20"), montant_taxes=None,
                         montant_ttc=None, base_fiscale="NON_PRECISEE")

    def test_idempotency_fingerprint_is_stable_and_payload_sensitive(self):
        first = {"reference": "INV-1", "amount": Decimal("10.00"), "paid": 2}
        reordered = {"paid": 2, "amount": Decimal("10.00"), "reference": "INV-1"}
        changed = {"reference": "INV-1", "amount": Decimal("11.00"), "paid": 2}
        self.assertEqual(empreinte_contenu(first), empreinte_contenu(reordered))
        self.assertNotEqual(empreinte_contenu(first), empreinte_contenu(changed))


if __name__ == "__main__":
    unittest.main()
