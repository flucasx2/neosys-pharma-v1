"""Unit tests for P3 acquisition evidence rules (no database required)."""
import unittest
from decimal import Decimal

from neosys_pharma.domain.acquisition_cost import (
    snapshot_cost, validate_acquisition_layer, validate_cost_correction,
)


class AcquisitionCostDomainTests(unittest.TestCase):
    def test_unknown_cost_is_not_replaced_by_zero(self):
        cost = snapshot_cost(amount=None, currency=None, price_basis=None)
        self.assertEqual(cost.status, "INCONNU")
        self.assertIsNone(cost.amount)
        self.assertIsNone(cost.currency)
        self.assertEqual(cost.price_basis, "NON_PRECISEE")

    def test_zero_is_known_only_when_source_and_currency_are_explicit(self):
        known_zero = snapshot_cost(amount="0", currency="xof", price_basis="HT")
        self.assertEqual(known_zero.status, "CONNU")
        self.assertEqual(known_zero.amount, Decimal("0"))
        self.assertEqual(known_zero.currency, "XOF")
        unknown_zero = snapshot_cost(amount="0", currency=None, price_basis="TTC")
        self.assertEqual(unknown_zero.status, "INCONNU")
        self.assertEqual(unknown_zero.amount, Decimal("0"))

    def test_price_basis_is_preserved_without_tax_inference(self):
        for basis in ("HT", "TTC", "NON_PRECISEE"):
            self.assertEqual(snapshot_cost(amount="2.45", currency="EUR", price_basis=basis).price_basis, basis)
        with self.assertRaises(ValueError):
            snapshot_cost(amount="2.45", currency="EUR", price_basis="TVA_INCLUSE")
        with self.assertRaises(ValueError):
            snapshot_cost(amount="2.45", currency="EUR", price_basis="")

    def test_invalid_source_amount_and_currency_are_rejected(self):
        for amount in (True, "-0.01", "NaN", "Infinity", "not-a-price"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                snapshot_cost(amount=amount, currency="XAF", price_basis="HT")
        for currency in ("EU", "USDX", "XĄF", "xof "):
            with self.subTest(currency=currency), self.assertRaises(ValueError):
                snapshot_cost(amount="1.00", currency=currency, price_basis="HT")

    def test_invalid_quantities_and_procurement_mode_are_rejected(self):
        base = dict(receipt_status="CONFIRME", paid_quantity=1, free_quantity=0,
                    movement_quantities=(1,))
        for field, value in (("paid_quantity", True), ("paid_quantity", -1),
                             ("free_quantity", 1.5), ("procurement_mode", "AUTOMATIQUE")):
            args = {**base, "procurement_mode": "LOCAL", field: value}
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                validate_acquisition_layer(**args)
        with self.assertRaises(ValueError):
            validate_acquisition_layer(
                receipt_status="CONFIRME", paid_quantity=1, free_quantity=0,
                movement_quantities=(0,), procurement_mode="LOCAL",
            )

    def test_paid_and_free_quantities_remain_distinct(self):
        total = validate_acquisition_layer(
            receipt_status="CONFIRME", paid_quantity=8, free_quantity=1,
            movement_quantities=(5, 4), procurement_mode="IMPORTATION",
        )
        self.assertEqual(total, 9)

    def test_no_layer_for_unconfirmed_receipt(self):
        with self.assertRaisesRegex(ValueError, "confirmée"):
            validate_acquisition_layer(
                receipt_status="BROUILLON", paid_quantity=1, free_quantity=0,
                movement_quantities=(1,), procurement_mode="LOCAL",
            )

    def test_zero_accepted_quantity_has_no_movement(self):
        self.assertEqual(validate_acquisition_layer(
            receipt_status="CONFIRME", paid_quantity=0, free_quantity=0,
            movement_quantities=(), procurement_mode="LOCAL",
        ), 0)
        with self.assertRaises(ValueError):
            validate_acquisition_layer(
                receipt_status="CONFIRME", paid_quantity=0, free_quantity=0,
                movement_quantities=(1,), procurement_mode="LOCAL",
            )

    def test_correction_requires_traceable_reason_and_known_source(self):
        corrected = validate_cost_correction(
            kind="COUT_CORRIGE", amount="3.10", currency="XAF",
            price_basis="NON_PRECISEE", justification="Facture rectificative reçue",
        )
        self.assertEqual(corrected.status, "CONNU")
        self.assertEqual(corrected.amount, Decimal("3.10"))
        with self.assertRaisesRegex(ValueError, "justification"):
            validate_cost_correction(
                kind="COUT_CORRIGE", amount="3.10", currency="XAF",
                price_basis="HT", justification="  ",
            )

    def test_unknown_requalification_cannot_carry_a_price(self):
        unknown = validate_cost_correction(
            kind="COUT_REQUALIFIE_INCONNU", amount=None, currency=None,
            price_basis="NON_PRECISEE", justification="Pièce justificative introuvable",
        )
        self.assertEqual(unknown.status, "INCONNU")
        with self.assertRaises(ValueError):
            validate_cost_correction(
                kind="COUT_REQUALIFIE_INCONNU", amount="1", currency="XAF",
                price_basis="HT", justification="Correction",
            )


if __name__ == "__main__":
    unittest.main()
