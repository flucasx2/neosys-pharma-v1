import copy
import unittest

from neosys_pharma.domain.stock_layer_assignment import (
    ErreurAffectationCouche,
    proposer_couche_univoque,
    quantite_active_affectation,
    valider_repartition,
    verifier_reprise_idempotente,
)


def movement(**changes):
    base = {"mouvement_id": "move-1", "organisation_id": "org-1", "site_id": "site-1",
            "stock_id": "stock-1", "lot_id": "lot-1", "produit_id": "product-1",
            "unite_stock": "unite", "nature_mouvement": "VENTE", "delta_physique": -5}
    return base | changes


def layer(layer_id="layer-1", **changes):
    base = {"couche_id": layer_id, "organisation_id": "org-1", "site_id": "site-1",
            "lot_ids": ["lot-1"], "produit_id": "product-1", "unite_stock": "unite",
            "quantite_disponible_demontree": 10}
    return base | changes


class StockLayerAssignmentDomainTests(unittest.TestCase):
    def test_single_layer_proposal_is_read_only_and_unique(self):
        move = movement()
        layers = [layer()]
        before = copy.deepcopy((move, layers))
        result = proposer_couche_univoque(mouvement=move, couches=layers)
        self.assertEqual(result.statut, "UNIVOQUE")
        self.assertEqual(result.couche_id, "layer-1")
        self.assertEqual((move, layers), before)

    def test_two_layers_never_trigger_fifo_or_fefo_choice(self):
        result = proposer_couche_univoque(
            mouvement=movement(), couches=[layer("layer-1"), layer("layer-2")])
        self.assertEqual(result.statut, "AMBIGU")
        self.assertIsNone(result.couche_id)
        self.assertEqual(result.candidates, ("layer-1", "layer-2"))

    def test_explicit_split_between_layers_is_valid_when_available(self):
        result = valider_repartition(mouvement=movement(delta_physique=-8),
            couches=[layer("layer-1", quantite_disponible_demontree=5),
                     layer("layer-2", quantite_disponible_demontree=5)],
            affectations=[{"couche_id":"layer-1", "quantite":5},
                          {"couche_id":"layer-2", "quantite":3}])
        self.assertEqual([row["quantite"] for row in result], [5, 3])

    def test_movement_quantity_overallocation_is_rejected(self):
        with self.assertRaisesRegex(ErreurAffectationCouche, "dépasse"):
            valider_repartition(mouvement=movement(delta_physique=-5), couches=[layer()],
                affectations=[{"couche_id":"layer-1", "quantite":6}])

    def test_layer_availability_overconsumption_is_rejected(self):
        with self.assertRaisesRegex(ErreurAffectationCouche, "disponibilité"):
            valider_repartition(mouvement=movement(delta_physique=-5),
                couches=[layer(quantite_disponible_demontree=4)],
                affectations=[{"couche_id":"layer-1", "quantite":5}])

    def test_unknown_historical_layer_availability_stays_unattributed(self):
        proposal = proposer_couche_univoque(mouvement=movement(),
            couches=[layer(quantite_disponible_demontree=None)])
        self.assertEqual(proposal.statut, "IMPOSSIBLE")
        with self.assertRaisesRegex(ErreurAffectationCouche, "disponibilité démontrable"):
            valider_repartition(mouvement=movement(),
                couches=[layer(quantite_disponible_demontree=None)],
                affectations=[{"couche_id":"layer-1", "quantite":1}])

    def test_scope_lot_product_unit_and_site_are_checked(self):
        cases = [layer(organisation_id="other-org"), layer(site_id="other-site"),
                 layer(lot_ids=["other-lot"]), layer(produit_id="other-product"),
                 layer(unite_stock="boite")]
        for incompatible in cases:
            with self.subTest(incompatible=incompatible):
                with self.assertRaises(ErreurAffectationCouche):
                    valider_repartition(mouvement=movement(), couches=[incompatible],
                        affectations=[{"couche_id":"layer-1", "quantite":1}])

    def test_transfer_in_can_keep_an_origin_layer_across_sites(self):
        move = movement(nature_mouvement="TRANSFERT_ENTREE", delta_physique=5)
        source_layer = layer(site_id="source-site", quantite_disponible_demontree=5)
        proposal = proposer_couche_univoque(mouvement=move, couches=[source_layer])
        self.assertEqual(proposal.statut, "IMPOSSIBLE")
        self.assertIn("mouvement sortant source", proposal.motif)

    def test_transfer_in_requires_demonstrated_source_quantity(self):
        with self.assertRaisesRegex(ErreurAffectationCouche, "sortie source"):
            valider_repartition(mouvement=movement(nature_mouvement="TRANSFERT_ENTREE", delta_physique=3),
                couches=[layer(site_id="source-site", quantite_disponible_demontree=10)],
                affectations=[{"couche_id":"layer-1", "quantite":3}])

    def test_idempotent_replay_requires_identical_allocation_payload(self):
        rows = [{"couche_id":"layer-1", "quantite":3, "methode_provenance":"EXPLICITE"}]
        self.assertTrue(verifier_reprise_idempotente(rows, rows))
        with self.assertRaisesRegex(ErreurAffectationCouche, "idempotence"):
            verifier_reprise_idempotente(rows, [{"couche_id":"layer-1", "quantite":4}])

    def test_append_only_reversal_net_quantity_is_bounded_by_original(self):
        events = [{"id_affectation":"a1", "type_evenement":"AFFECTATION", "quantite":6},
                  {"id_affectation":"c1", "type_evenement":"CONTREPASSATION",
                   "affectation_origine_id":"a1", "quantite":2}]
        self.assertEqual(quantite_active_affectation(affectations=events,
            affectation_origine_id="a1"), 4)
        events.append({"id_affectation":"c2", "type_evenement":"CONTREPASSATION",
                       "affectation_origine_id":"a1", "quantite":5})
        with self.assertRaises(ErreurAffectationCouche):
            quantite_active_affectation(affectations=events, affectation_origine_id="a1")


if __name__ == "__main__":
    unittest.main()
