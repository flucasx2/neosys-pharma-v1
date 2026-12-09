from decimal import Decimal
from types import SimpleNamespace
import unittest

from neosys_pharma.domain.import_paiement_facture import (
    ErreurRapprochementFinancier, solde_facture, solde_paiement,
    valider_affectation_facture, versions_a_reevaluer,
)


class RapprochementPaiementFactureTests(unittest.TestCase):
    def test_acompte_proforma_puis_facture_ne_double_pas_le_paiement(self):
        # La trace documentaire proforma (400) n'est pas fournie comme dette
        # financière; seul le nouvel appariement à la facture compte.
        self.assertEqual(solde_paiement("400", []), Decimal("400"))
        self.assertEqual(solde_facture("950", ["400"]), Decimal("550"))

    def test_plusieurs_paiements_et_factures_partielles(self):
        self.assertEqual(solde_paiement("600", ["250", "100"]), Decimal("250"))
        self.assertEqual(solde_facture("950", ["400", "250"]), Decimal("300"))

    def test_meme_paiement_reparti_sur_plusieurs_factures(self):
        self.assertEqual(solde_paiement("500", ["175", "225"]), Decimal("100"))

    def test_annulation_restitue_la_disponibilite_sans_effacer_historique(self):
        actif = ["100", "50"]  # L'affectation annulée n'est pas dans la somme active.
        self.assertEqual(solde_paiement("400", actif), Decimal("250"))

    def test_refuse_depassement_du_paiement(self):
        with self.assertRaises(ErreurRapprochementFinancier) as ctx:
            valider_affectation_facture(montant="101", devise_paiement="USD",
                devise_facture="USD", statut_paiement="ENREGISTRE",
                statut_facture="ENREGISTREE", disponible_paiement="100",
                solde_facture_courant="500")
        self.assertEqual(ctx.exception.code, "PLAFOND_PAIEMENT_DEPASSE")

    def test_refuse_depassement_facture(self):
        with self.assertRaises(ErreurRapprochementFinancier) as ctx:
            valider_affectation_facture(montant="201", devise_paiement="USD",
                devise_facture="USD", statut_paiement="ENREGISTRE",
                statut_facture="ENREGISTREE", disponible_paiement="500",
                solde_facture_courant="200")
        self.assertEqual(ctx.exception.code, "PLAFOND_FACTURE_DEPASSE")

    def test_montant_non_positif_et_precision_superieure_refuses(self):
        for amount, expected in (("0", "MONTANT_POSITIF_REQUIS"), ("0.00001", "PRECISION_MONTANT")):
            with self.subTest(amount=amount):
                with self.assertRaises(ErreurRapprochementFinancier) as ctx:
                    valider_affectation_facture(montant=amount, devise_paiement="USD",
                        devise_facture="USD", statut_paiement="ENREGISTRE",
                        statut_facture="ENREGISTREE", disponible_paiement="100",
                        solde_facture_courant="200")
                self.assertEqual(ctx.exception.code, expected)

    def test_devise_differente_refusee_sans_conversion(self):
        with self.assertRaises(ErreurRapprochementFinancier) as ctx:
            valider_affectation_facture(montant="50", devise_paiement="EUR",
                devise_facture="USD", statut_paiement="ENREGISTRE",
                statut_facture="ENREGISTREE", disponible_paiement="100",
                solde_facture_courant="200")
        self.assertEqual(ctx.exception.code, "DEVISE_INCOMPATIBLE")

    def test_facture_annulee_contestee_ou_paiement_annule_bloques(self):
        for payment_status, invoice_status, code in (
            ("ANNULE", "ENREGISTREE", "PAIEMENT_INACTIF"),
            ("ENREGISTRE", "ANNULEE", "FACTURE_NON_ELIGIBLE"),
            ("ENREGISTRE", "CONTESTEE", "FACTURE_NON_ELIGIBLE"),
        ):
            with self.subTest(payment_status=payment_status, invoice_status=invoice_status):
                with self.assertRaises(ErreurRapprochementFinancier) as ctx:
                    valider_affectation_facture(montant="1", devise_paiement="USD",
                        devise_facture="USD", statut_paiement=payment_status,
                        statut_facture=invoice_status, disponible_paiement="10",
                        solde_facture_courant="10")
                self.assertEqual(ctx.exception.code, code)

    def test_ttc_absent_ne_devient_pas_un_plafond_invente(self):
        with self.assertRaises(ErreurRapprochementFinancier) as ctx:
            solde_facture(None, [])
        self.assertEqual(ctx.exception.code, "MONTANT_TTC_REQUIS")

    def test_affectation_sur_ancienne_version_doit_etre_reevaluee_explicitement(self):
        rows = [SimpleNamespace(version_facture_id="v1"), SimpleNamespace(version_facture_id="v2")]
        self.assertEqual(versions_a_reevaluer("v2", rows), (rows[0],))


if __name__ == "__main__":
    unittest.main()
