"""Pure report/read rules for P3 acquisition costs; no SQL or FastAPI required."""
import unittest
import io
from zipfile import ZipFile
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace as NS
from uuid import uuid4

from neosys_pharma.domain.acquisition_cost_report import (
    assert_stock_read_scope, couches_export_text, cout_effectif_payload,
    effective_cost_record, valorisation_couche,
)
from neosys_pharma.infrastructure.etats_exports import csv_export, xlsx_export


class AcquisitionCostReportTests(unittest.TestCase):
    def setUp(self):
        self.layer_id = uuid4()
        self.layer = NS(
            id_couche=self.layer_id, bon_id=uuid4(), ligne_reception_id=uuid4(),
            ligne_commande_id=uuid4(), produit_id=uuid4(), conditionnement_id=uuid4(),
            site_id=uuid4(), quantite_payante=8, quantite_gratuite=1, quantite_stock=9,
            unite_stock="unité", facteur_numerateur=1, facteur_denominateur=1,
            mode_approvisionnement="LOCAL", statut_cout="CONNU",
            prix_unitaire_source=Decimal("12.50"), devise="XAF", base_prix="HT",
            provenance={"document": "proforma"}, cree_le=datetime(2026, 12, 7, tzinfo=timezone.utc),
        )

    def test_latest_correction_becomes_effective_without_replacing_source(self):
        older = NS(couche_id=self.layer_id, revision=1, statut_cout="CONNU", prix_unitaire_source=Decimal("13"),
                   devise="XAF", base_prix="HT", provenance={"source": "facture"}, acteur_id=uuid4(),
                   cree_le=datetime(2026, 12, 7, tzinfo=timezone.utc), justification="Correction initiale")
        latest = NS(couche_id=self.layer_id, revision=2, statut_cout="CONNU", prix_unitaire_source=Decimal("14"),
                    devise="XAF", base_prix="TTC", provenance={"source": "avoir"}, acteur_id=uuid4(),
                    cree_le=datetime(2026, 12, 8, tzinfo=timezone.utc), justification="Document rectificatif")
        effective = effective_cost_record(self.layer, [latest, older])
        result = cout_effectif_payload(self.layer, effective)
        self.assertEqual(result["cout_source"]["montant_unitaire"], "12.50")
        self.assertEqual(result["cout_effectif"]["montant_unitaire"], "14")
        self.assertEqual(result["cout_effectif"]["revision_correction"], 2)
        self.assertEqual(result["cout_effectif"]["base_prix"], "TTC")
        self.assertEqual(result["quantite_payante"], 8)
        self.assertEqual(result["quantite_gratuite"], 1)

    def test_unknown_effective_cost_is_non_valued(self):
        status, reason = valorisation_couche("INCONNU", None, None, "NON_PRECISEE")
        self.assertEqual(status, "NON VALORISABLE")
        self.assertIn("inconnu", reason)

    def test_known_source_does_not_claim_current_stock_total(self):
        status, reason = valorisation_couche("CONNU", Decimal("12.50"), "XAF", "HT")
        self.assertEqual(status, "COÛT SOURCE CONNU — VALEUR DU STOCK NON CALCULÉE")
        self.assertIn("sorties", reason)
        self.assertEqual(valorisation_couche("CONNU", Decimal("12.50"), "XAF", "NON_PRECISEE")[0], "NON VALORISABLE")

    def test_site_and_location_scope_is_enforced(self):
        org, site, location = uuid4(), uuid4(), uuid4()
        self.assertTrue(assert_stock_read_scope(
            requested_organisation=org, requested_site=site,
            layer_organisation=org, layer_site=site,
            location_id=location, allowed_locations=[location],
        ))
        with self.assertRaises(PermissionError):
            assert_stock_read_scope(
                requested_organisation=org, requested_site=site,
                layer_organisation=org, layer_site=site,
                location_id=location, allowed_locations=[],
            )
        with self.assertRaises(PermissionError):
            assert_stock_read_scope(
                requested_organisation=org, requested_site=site,
                layer_organisation=org, layer_site=uuid4(),
                location_id=location, allowed_locations=[location],
            )

    def test_export_summary_keeps_paid_and_free_amounts_and_currency(self):
        effective = effective_cost_record(self.layer, [])
        item = cout_effectif_payload(self.layer, effective)
        item["reference_reception"] = "BR-EXEMPLE"
        text = couches_export_text([item])
        self.assertIn("payant 8 + gratuit 1", text)
        self.assertIn("12.50 XAF HT", text)

    def test_existing_stock_exports_include_acquisition_cost_summary(self):
        effective = effective_cost_record(self.layer, [])
        item = cout_effectif_payload(self.layer, effective)
        item.update(reference_reception="BR-EXEMPLE", produit="Produit test", conditionnement="Boîte",
                    emplacement="Réserve", lot="LOT-1", peremption=None, physique=9,
                    reserve=0, vendable=9, cout_unitaire=None, montant=None,
                    motif_valorisation="Aucune méthode de sortie des couches.")
        item["couches_acquisition"] = couches_export_text([item])
        report = {
            "columns": [{"key": key, "label": key} for key in
                        ("produit", "couches_acquisition", "motif_valorisation")],
            "items": [item], "organisation_id": "org", "site_id": "site",
            "reference": "report", "genere_le": "2026-12-07T00:00:00+00:00",
            "titre": "Valorisation", "genre": "valorisation",
            "synthese": {"lignes_non_valorisables": 1, "total_valorisation": None,
                         "devise": None, "totaux_quantites": {}},
            "filtres": {}, "inventaire": None, "notes": [],
            "organisation": "Demo", "site": "LBV", "total": 1,
        }
        self.assertIn("payant 8 + gratuit 1", csv_export(report).decode("utf-8-sig"))
        with ZipFile(io.BytesIO(xlsx_export(report))) as archive:
            sheet = archive.read("xl/worksheets/sheet2.xml").decode("utf-8")
        self.assertIn("payant 8 + gratuit 1", sheet)


if __name__ == "__main__":
    unittest.main()
