"""Pure contract tests for the P3/P7/P8 read adapter."""
import unittest
from decimal import Decimal
from types import SimpleNamespace as NS

from neosys_pharma.domain.acquisition_cost_correction_plan_adapter import planifier_depuis_snapshots


class ReadAdapterTests(unittest.TestCase):
    def setUp(self):
        self.layer = NS(
            id_couche="layer-a", quantite_stock=100, quantite_payante=8, quantite_gratuite=2,
            facteur_numerateur=10, facteur_denominateur=1, prix_unitaire_source=Decimal("12.0000"),
            devise="EUR", base_prix="HT", statut_cout="CONNU", provenance={"source": "P6"},
        )
        self.invoice = {"facture_id": "invoice-a", "version_id": "invoice-version-2",
                        "ligne_facture_id": "invoice-line-a", "statut": "RAPPROCHEE",
                        "revision": 2, "conditions_fiscales_documentees": True}
        self.item = {
            "statut_calcul": "FINALISABLE", "cout_total_previsionnel": "120.0000",
            "cout_unitaire_unite_stock": "1.2000", "devise": "EUR", "base_prix": "HT",
            "facture": self.invoice,
            "diagnostic_couche_p3": {"cout_p8_qualifie": True},
            "frais_sources": [],
        }
        self.stock = {"bucket_ref": "stock:a", "nature": "STOCK_DISPONIBLE", "quantite": 100,
                      "statut_tracabilite": "TRACE", "quantite_attribuable": 100,
                      "couche_id": "layer-a", "mouvement_id": "receipt-a",
                      "site_id": "site-a", "stock_id": "bin-a"}

    def plan(self, *, item=None, layer=None, disposition=None, corrections=None):
        return planifier_depuis_snapshots(
            couche=layer or self.layer, corrections=corrections or [],
            projection_items=[item or self.item], dispositions=[disposition or self.stock],
            organisation_id="org-a", dossier_id="dossier-a",
        )

    def test_normalizes_paid_and_free_units_using_persisted_factor(self):
        result = self.plan()
        self.assertEqual(result["cout_historique_effectif"]["cout_unitaire_stock"], "0.9600")
        self.assertEqual(result["correction_p8_proposee"]["cout_unitaire_compare"], "1.2000")
        self.assertEqual(result["correction_p8_proposee"]["ecart_total_trace"], "24.0000")
        self.assertEqual(result["reference_calcul_source"], "P8-PROJECTION:dossier-a:layer-a")
        self.assertEqual(result["plan_statut"], "PLAN_PREPARE_NON_APPLIQUE")
        self.assertFalse(result["application_effectuee"])

    def test_unmatched_package_snapshot_blocks_instead_of_guessing(self):
        layer = NS(**{**self.layer.__dict__, "facteur_numerateur": 9})
        result = self.plan(layer=layer)
        self.assertEqual(result["plan_statut"], "BLOQUEE")
        self.assertIn("COUT_HISTORIQUE_CONNU_INCOMPLET", result["motifs_blocage"])

    def test_invoice_without_exact_persisted_version_is_blocked(self):
        item = {**self.item, "facture": {"statut": "RAPPROCHEE", "conditions_fiscales_documentees": True}}
        result = self.plan(item=item)
        self.assertEqual(result["plan_statut"], "BLOQUEE")
        self.assertIn("FACTURE_P7_ABSENTE_NON_EXACTE_OU_NON_RAPPROCHEE", result["motifs_blocage"])

    def test_persisted_correction_chain_is_normalized_and_kept(self):
        correction = NS(id_correction="corr-a", revision=1, correction_precedente_id=None,
                        statut_cout="CONNU", prix_unitaire_source=Decimal("15.0000"), devise="EUR",
                        base_prix="HT", provenance={"source": "correction"})
        result = self.plan(corrections=[correction])
        self.assertEqual(result["cout_historique_effectif"]["revision_correction"], 1)
        self.assertEqual(result["cout_historique_effectif"]["cout_unitaire_stock"], "1.2000")
        self.assertEqual(result["historique_cout"]["corrections"][0]["id_correction"], "corr-a")
        self.assertEqual(result["correction_p8_proposee"]["ecart_total_trace"], "0.0000")

    def test_p1_snapshot_proof_is_required_for_a_foreign_incorporable_fee(self):
        item = {**self.item, "frais_sources": [{
            "frais_id": "fee-a", "version_id": "fee-version-3", "revision_frais": 3,
            "revision_qualification": 2, "reference": "FEE-A", "montant": "2.0000",
            "devise": "USD", "decision_qualification": "INCORPORABLE",
            "traitement_fiscal": "NON_RECUPERABLE", "statut": "JUSTIFIE",
            "motif_qualification": "Facture de transport", "incorpore_dans_simulation": True,
            "conversion_historique": {"snapshot_id": "fx-1", "taux": "0.91",
                                      "devise_source": "USD", "devise_cible": "EUR"},
        }]}
        result = self.plan(item=item)
        self.assertNotIn("CONVERSION_FRAIS_P1_HISTORIQUE_ABSENTE_OU_INVALIDE",
                         result["motifs_blocage"])
        self.assertIn("FRAIS:fee-version-3:3", result["version_qualification_p8"])

        item["frais_sources"][0]["conversion_historique"] = {
            "snapshot_id": "fx-bad", "taux": "0", "devise_source": "USD", "devise_cible": "EUR"}
        result = self.plan(item=item)
        self.assertIn("CONVERSION_FRAIS_P1_HISTORIQUE_ABSENTE_OU_INVALIDE",
                      result["motifs_blocage"])

    def test_missing_trace_is_explicitly_blocked_and_never_gets_amount(self):
        disposition = {"bucket_ref": "unknown", "nature": "NON_ATTRIBUABLE", "quantite": 100,
                       "statut_tracabilite": "INDETERMINE", "quantite_attribuable": 0}
        result = self.plan(disposition=disposition)
        self.assertEqual(result["plan_statut"], "BLOQUEE")
        self.assertEqual(result["impacts_indicatifs"][0]["ecart_indicatif"], None)


if __name__ == "__main__":
    unittest.main()
