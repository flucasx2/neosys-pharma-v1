"""Création atomique des couches d'acquisition P3 depuis P7 confirmé."""
from __future__ import annotations

from typing import Callable
from uuid import UUID

from sqlalchemy import func, select

from neosys_pharma.domain.acquisition_cost import (
    snapshot_cost, validate_acquisition_layer, validate_cost_correction,
)
from neosys_pharma.domain.acquisition_cost_report import (
    assert_stock_read_scope, cout_effectif_payload, effective_cost_record,
)
from neosys_pharma.infrastructure.acquisition_cost_models import (
    CoucheAcquisitionModel, CoucheAcquisitionMouvementModel,
    CorrectionCoucheAcquisitionModel,
)
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel
from neosys_pharma.infrastructure.commandes_fournisseur_models import CommandeFournisseurModel
from neosys_pharma.infrastructure.organisation_models import EmplacementModel
from neosys_pharma.infrastructure.reception_models import BonReceptionModel, DetailLotReceptionModel
from neosys_pharma.infrastructure.stock_models import LotModel, MouvementStockModel, StockEmplacementModel


class AcquisitionCostError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class AcquisitionCostService:
    """Session-scoped service; never commits or changes inventory quantities."""

    def __init__(self, session):
        self.s = session

    def cout_effectif(self, *, couche_id: UUID, organisation_id: UUID):
        """Return the latest append-only correction, or the immutable source layer."""
        layer = self.s.scalar(select(CoucheAcquisitionModel).where(
            CoucheAcquisitionModel.id_couche == couche_id,
            CoucheAcquisitionModel.organisation_id == organisation_id,
        ))
        if layer is None:
            raise AcquisitionCostError("COUCHE_ACQUISITION_INTROUVABLE", "Couche d’acquisition introuvable dans l’organisation.")
        return self.couts_effectifs([layer], organisation_id)[layer.id_couche]

    def couts_effectifs(self, layers, organisation_id: UUID):
        """Bulk effective-cost lookup, preferring the newest append-only correction."""
        layers = list(layers)
        if not layers:
            return {}
        ids = [row.id_couche for row in layers]
        corrections = self.s.scalars(select(CorrectionCoucheAcquisitionModel).where(
            CorrectionCoucheAcquisitionModel.organisation_id == organisation_id,
            CorrectionCoucheAcquisitionModel.couche_id.in_(ids),
        ).order_by(CorrectionCoucheAcquisitionModel.revision.desc()))
        corrections = list(corrections)
        return {layer.id_couche: effective_cost_record(layer, corrections) for layer in layers}

    def _entries(self, *, organisation_id, site_id, emplacement_ids, couche_ids=None,
                 mouvement_ids=None, stock_ids=None, lot_id=None):
        if not emplacement_ids or (couche_ids is not None and not couche_ids):
            return []
        layer = CoucheAcquisitionModel
        link = CoucheAcquisitionMouvementModel
        detail = DetailLotReceptionModel
        movement = MouvementStockModel
        balance = StockEmplacementModel
        lot = LotModel
        pack = ConditionnementModel
        product = ProduitModel
        location = EmplacementModel
        query = select(layer, link, detail, BonReceptionModel, CommandeFournisseurModel,
                       movement, balance, lot, pack, product, location)
        query = query.join(link, (link.couche_id == layer.id_couche) & (link.organisation_id == layer.organisation_id))
        query = query.join(detail, (detail.id_detail == link.detail_reception_id) & (detail.organisation_id == link.organisation_id) & (detail.bon_id == link.bon_id))
        query = query.join(BonReceptionModel, (BonReceptionModel.id_bon == layer.bon_id) & (BonReceptionModel.organisation_id == layer.organisation_id) & (BonReceptionModel.site_id == layer.site_id))
        query = query.join(CommandeFournisseurModel, (CommandeFournisseurModel.id_commande == BonReceptionModel.commande_id) & (CommandeFournisseurModel.organisation_id == layer.organisation_id) & (CommandeFournisseurModel.site_id == layer.site_id))
        query = query.join(movement, (movement.id == link.mouvement_id) & (movement.organisation_id == link.organisation_id))
        query = query.join(balance, (balance.id == movement.stock_id) & (balance.organisation_id == movement.organisation_id))
        query = query.join(lot, (lot.id == link.lot_id) & (lot.organisation_id == link.organisation_id))
        query = query.join(pack, (pack.id_conditionnement == layer.conditionnement_id) & (pack.produit_id == layer.produit_id) & (pack.organisation_id == layer.organisation_id))
        query = query.join(product, (product.id_produit == layer.produit_id) & (product.organisation_id == layer.organisation_id))
        query = query.join(location, (location.id_emplacement == balance.emplacement_id) & (location.site_id == site_id))
        query = query.where(layer.organisation_id == organisation_id, layer.site_id == site_id,
                            balance.site_id == site_id, balance.emplacement_id.in_(emplacement_ids))
        if couche_ids is not None:
            query = query.where(layer.id_couche.in_(couche_ids))
        if mouvement_ids is not None:
            query = query.where(link.mouvement_id.in_(mouvement_ids))
        if stock_ids is not None:
            query = query.where(balance.id.in_(stock_ids))
        if lot_id is not None:
            query = query.where(link.lot_id == lot_id)
        rows = list(self.s.execute(query.order_by(layer.cree_le.desc(), link.id_liaison)).all())
        for row in rows:
            assert_stock_read_scope(
                requested_organisation=organisation_id, requested_site=site_id,
                layer_organisation=row[0].organisation_id, layer_site=row[0].site_id,
                location_id=row[10].id_emplacement, allowed_locations=emplacement_ids,
            )
        return rows

    @staticmethod
    def _entry_payload(row, effective):
        layer, link, detail, bon, command, movement, balance, lot, pack, product, location = row
        payload = cout_effectif_payload(layer, effective)
        payload.update({
            "reference_reception": bon.reference,
            "date_confirmation": bon.confirme_le.isoformat() if bon.confirme_le else None,
            "reference_commande": command.reference,
            "produit": product.nom,
            "lot": lot.numero,
            "peremption": lot.peremption.isoformat() if lot.peremption else None,
            "emplacement_id": str(location.id_emplacement),
            "emplacement": location.nom,
            "stock_id": str(balance.id),
            "mouvement": {
                "id": str(movement.id), "date": movement.date.isoformat(),
                "quantite_stock": detail.quantite_acceptee_stock,
                "lot_id": str(detail.lot_id), "detail_reception_id": str(detail.id_detail),
            },
        })
        return payload

    def lire_pour_mouvements(self, *, mouvement_ids, organisation_id, site_id, emplacement_ids):
        rows = self._entries(organisation_id=organisation_id, site_id=site_id,
                             emplacement_ids=emplacement_ids, mouvement_ids=mouvement_ids)
        effective = self.couts_effectifs([row[0] for row in rows], organisation_id)
        grouped = {str(move_id): [] for move_id in mouvement_ids}
        for row in rows:
            grouped.setdefault(str(row[5].id), []).append(self._entry_payload(row, effective[row[0].id_couche]))
        return grouped

    def lire_pour_stocks(self, *, stock_ids, organisation_id, site_id, emplacement_ids):
        rows = self._entries(organisation_id=organisation_id, site_id=site_id,
                             emplacement_ids=emplacement_ids, stock_ids=stock_ids)
        effective = self.couts_effectifs([row[0] for row in rows], organisation_id)
        grouped = {str(stock_id): [] for stock_id in stock_ids}
        for row in rows:
            grouped.setdefault(str(row[6].id), []).append(self._entry_payload(row, effective[row[0].id_couche]))
        return grouped

    def lire_couches_acquisition(self, *, organisation_id, site_id, emplacement_ids,
                                 page=1, page_size=25, mouvement_id=None, lot_id=None,
                                 produit_id=None, conditionnement_id=None):
        if not emplacement_ids:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        layer, link, movement, balance = (CoucheAcquisitionModel, CoucheAcquisitionMouvementModel,
                                          MouvementStockModel, StockEmplacementModel)
        visible = select(link.id_liaison).join(movement, movement.id == link.mouvement_id).join(balance, balance.id == movement.stock_id).where(
            link.couche_id == layer.id_couche, link.organisation_id == organisation_id,
            movement.organisation_id == organisation_id, balance.organisation_id == organisation_id,
            balance.site_id == site_id, balance.emplacement_id.in_(emplacement_ids),
        )
        if mouvement_id:
            visible = visible.where(link.mouvement_id == mouvement_id)
        if lot_id:
            visible = visible.where(link.lot_id == lot_id)
        query = select(layer).where(layer.organisation_id == organisation_id, layer.site_id == site_id, visible.exists())
        if produit_id:
            query = query.where(layer.produit_id == produit_id)
        if conditionnement_id:
            query = query.where(layer.conditionnement_id == conditionnement_id)
        total = self.s.scalar(select(func.count()).select_from(query.with_only_columns(layer.id_couche).distinct().subquery())) or 0
        layers = list(self.s.scalars(query.order_by(layer.cree_le.desc(), layer.id_couche).offset((page - 1) * page_size).limit(page_size)))
        ids = [row.id_couche for row in layers]
        rows = self._entries(organisation_id=organisation_id, site_id=site_id, emplacement_ids=emplacement_ids,
                             couche_ids=ids, mouvement_ids=[mouvement_id] if mouvement_id else None, lot_id=lot_id)
        effective = self.couts_effectifs(layers, organisation_id)
        grouped = {row.id_couche: [] for row in layers}
        for row in rows:
            grouped[row[0].id_couche].append(self._entry_payload(row, effective[row[0].id_couche]))
        items = []
        for layer_row in layers:
            entries = grouped[layer_row.id_couche]
            if entries:
                item = dict(entries[0])
                item["mouvements"] = [entry["mouvement"] | {
                    "lot": entry["lot"], "peremption": entry["peremption"],
                    "emplacement": entry["emplacement"], "stock_id": entry["stock_id"],
                } for entry in entries]
                items.append(item)
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    def enregistrer_reception_confirmee(self, *, bon, commande, ligne_reception, ligne_commande, details):
        if bon.statut != "CONFIRME" or bon.confirme_par is None or bon.confirme_le is None:
            raise AcquisitionCostError("RECEPTION_NON_CONFIRMEE", "Le coût ne peut être tracé qu'après confirmation P7.")
        accepted_paid = int(ligne_reception.acceptee_payante)
        accepted_free = int(ligne_reception.acceptee_gratuite)
        movement_quantities = tuple(int(detail.quantite_acceptee_stock) for detail in details)
        try:
            total = validate_acquisition_layer(
                receipt_status=bon.statut, paid_quantity=accepted_paid,
                free_quantity=accepted_free, movement_quantities=movement_quantities,
                procurement_mode=bon.mode_approvisionnement,
            )
        except ValueError as exc:
            raise AcquisitionCostError("COUCHE_ACQUISITION_INVALIDE", str(exc)) from exc
        if total == 0:
            return None
        ratio_num, ratio_den = ligne_reception.facteur_numerateur, ligne_reception.facteur_denominateur
        source_packs = accepted_paid + accepted_free
        if source_packs * ratio_num % ratio_den or source_packs * ratio_num // ratio_den != total:
            raise AcquisitionCostError("QUANTITE_COUCHE_INCOHERENTE", "Les mouvements P3 ne correspondent pas aux quantités P7 acceptées.")

        # This unique key is also the idempotency boundary at the database layer.
        existing = self.s.scalar(select(CoucheAcquisitionModel).where(
            CoucheAcquisitionModel.organisation_id == bon.organisation_id,
            CoucheAcquisitionModel.ligne_reception_id == ligne_reception.id_ligne_reception,
        ).with_for_update())
        if existing is not None:
            raise AcquisitionCostError("COUCHE_ACQUISITION_DEJA_CREEE", "Une couche existe déjà pour cette ligne de réception.")

        source = dict(ligne_commande.instantane_commercial or {})
        price = ligne_commande.prix_unitaire
        currency = ligne_commande.devise or commande.devise
        basis = getattr(ligne_commande, "base_prix_snapshot", None) or source.get("base_prix") or "NON_PRECISEE"
        try:
            cost = snapshot_cost(amount=price, currency=currency, price_basis=basis)
        except ValueError as exc:
            raise AcquisitionCostError("COUT_SOURCE_INVALIDE", str(exc)) from exc
        product_id, pack_id = ligne_commande.produit_id, ligne_commande.conditionnement_id
        layer = CoucheAcquisitionModel(
            organisation_id=bon.organisation_id, site_id=bon.site_id, bon_id=bon.id_bon,
            ligne_reception_id=ligne_reception.id_ligne_reception,
            ligne_commande_id=ligne_commande.id_ligne, produit_id=product_id,
            conditionnement_id=pack_id, quantite_payante=accepted_paid,
            quantite_gratuite=accepted_free, quantite_stock=total,
            unite_stock=details[0].unite_stock,
            facteur_numerateur=ratio_num, facteur_denominateur=ratio_den,
            prix_unitaire_source=cost.amount, devise=cost.currency,
            base_prix=cost.price_basis, statut_cout=cost.status,
            mode_approvisionnement=bon.mode_approvisionnement,
            provenance={
                "source": "P6_P7_CONFIRMATION", "commande_id": str(ligne_commande.commande_id),
                "ligne_commande_id": str(ligne_commande.id_ligne),
                "bon_id": str(bon.id_bon), "ligne_reception_id": str(ligne_reception.id_ligne_reception),
                "fournisseur_id": str(commande.fournisseur_id),
                "reference_commande": commande.reference,
                "reference_fournisseur": source.get("reference_fournisseur"),
                "cip_fournisseur": source.get("cip_fournisseur"),
                "prix_source": source.get("prix_source"),
                "base_prix_declaree": cost.price_basis,
                "confirme_par": str(bon.confirme_par), "confirme_le": bon.confirme_le.isoformat(),
            },
        )
        self.s.add(layer)
        self.s.flush()
        for detail in details:
            self.s.add(CoucheAcquisitionMouvementModel(
                organisation_id=bon.organisation_id, couche_id=layer.id_couche,
                detail_reception_id=detail.id_detail, bon_id=bon.id_bon,
                site_id=bon.site_id, lot_id=detail.lot_id, mouvement_id=detail.mouvement_id,
                quantite_stock=detail.quantite_acceptee_stock,
            ))
        self.s.flush()
        return layer

    def corriger(self, *, couche_id: UUID, organisation_id: UUID, acteur_id: UUID,
                 kind: str, amount, currency, price_basis, justification: str,
                 authorize: Callable[[str, UUID], None], provenance: dict | None = None):
        """Append a correction; original acquisition evidence is never updated."""
        authorize("stock.cout.corriger", organisation_id)
        layer = self.s.scalar(select(CoucheAcquisitionModel).where(
            CoucheAcquisitionModel.id_couche == couche_id,
            CoucheAcquisitionModel.organisation_id == organisation_id,
        ).with_for_update())
        if layer is None:
            raise AcquisitionCostError("COUCHE_ACQUISITION_INTROUVABLE", "Couche d’acquisition introuvable dans l’organisation.")
        latest = self.s.scalar(select(CorrectionCoucheAcquisitionModel).where(
            CorrectionCoucheAcquisitionModel.organisation_id == organisation_id,
            CorrectionCoucheAcquisitionModel.couche_id == couche_id,
        ).order_by(CorrectionCoucheAcquisitionModel.revision.desc()).with_for_update())
        try:
            snapshot = validate_cost_correction(
                kind=kind, amount=amount, currency=currency,
                price_basis=price_basis, justification=justification,
            )
        except ValueError as exc:
            raise AcquisitionCostError("CORRECTION_COUT_INVALIDE", str(exc)) from exc
        row = CorrectionCoucheAcquisitionModel(
            organisation_id=organisation_id, couche_id=couche_id,
            correction_precedente_id=latest.id_correction if latest else None,
            revision=(latest.revision + 1) if latest else 1,
            type_correction=kind, statut_cout=snapshot.status,
            prix_unitaire_source=snapshot.amount, devise=snapshot.currency,
            base_prix=snapshot.price_basis, provenance=provenance or {},
            justification=justification.strip(), acteur_id=acteur_id,
        )
        self.s.add(row)
        self.s.flush()
        return row
