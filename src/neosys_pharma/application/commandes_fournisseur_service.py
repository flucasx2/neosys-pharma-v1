"""Commandes fournisseurs P6-03 : commandes commerciales, sans écriture P2/P3."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError

from neosys_pharma.domain.commandes_fournisseur import quantite_ug
from neosys_pharma.domain.catalogue import OperationAdmissibilite
from neosys_pharma.application.catalogue_qualification import CatalogueQualificationService
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel
from neosys_pharma.infrastructure.commandes_fournisseur_models import (
    CommandeFournisseurModel, EvenementCommandeFournisseurModel, LigneCommandeFournisseurModel,
)
from neosys_pharma.infrastructure.fournisseurs_models import (
    ConditionsCommercialesFournisseurModel, EvenementFournisseurModel, FournisseurModel, ProduitFournisseurModel,
    RegleUGFournisseurModel, TarifFournisseurModel,
)
from neosys_pharma.infrastructure.monnaie_models import OrganisationMonnaieModel
from neosys_pharma.infrastructure.organisation_models import OrganisationModel, SiteModel
from neosys_pharma.infrastructure.reapprovisionnement_models import LigneListeCommandeModel, ListeCommandeModel
from neosys_pharma.infrastructure.securite_models import (
    AffectationRoleModel, AffectationSiteModel, RoleModel, UtilisateurModel,
)


ACTIVE_ALLOCATION_STATUSES = ("EN_PREPARATION", "VALIDEE", "TRANSMISE")


def _json(value):
    if isinstance(value, dict): return {k: _json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)): return [_json(v) for v in value]
    if isinstance(value, (date, datetime)): return value.isoformat()
    if hasattr(value, "hex"): return str(value)
    if isinstance(value, Decimal): return str(value)
    return value


class CommandesFournisseurService:
    def __init__(self, session): self.session = session

    def _lock_validation_scope(self, org):
        organisation = self.session.scalar(select(OrganisationModel).where(
            OrganisationModel.id_organisation == org,
        ).with_for_update())
        if organisation is None:
            raise LookupError("Organisation introuvable.")
        return organisation

    def _site(self, org, site):
        row = self.session.scalar(select(SiteModel).where(SiteModel.id_site == site, SiteModel.organisation_id == org, SiteModel.actif.is_(True)))
        if row is None: raise LookupError("Site introuvable ou inactif dans cette organisation.")
        return row

    def _supplier(self, org, supplier_id, active_only=True):
        stmt=select(FournisseurModel).where(FournisseurModel.id_fournisseur == supplier_id, FournisseurModel.organisation_id == org)
        if active_only: stmt=stmt.where(FournisseurModel.actif.is_(True))
        row = self.session.scalar(stmt)
        if row is None: raise LookupError("Fournisseur introuvable dans cette organisation.")
        return row

    def _product_pack(self, org, product_id, pack_id):
        product = self.session.scalar(select(ProduitModel).where(ProduitModel.id_produit == product_id, ProduitModel.organisation_id == org, ProduitModel.actif.is_(True)))
        pack = self.session.scalar(select(ConditionnementModel).where(ConditionnementModel.id_conditionnement == pack_id, ConditionnementModel.produit_id == product_id, ConditionnementModel.organisation_id == org, ConditionnementModel.actif.is_(True)))
        if product is None or pack is None: raise LookupError("Produit ou conditionnement introuvable dans cette organisation.")
        return product, pack

    def _offer(self, org, supplier_id, pack_id, on_date):
        offer = self.session.scalar(select(ProduitFournisseurModel).where(ProduitFournisseurModel.organisation_id == org, ProduitFournisseurModel.fournisseur_id == supplier_id, ProduitFournisseurModel.conditionnement_id == pack_id, ProduitFournisseurModel.actif.is_(True), ProduitFournisseurModel.date_debut <= on_date, (ProduitFournisseurModel.date_fin.is_(None) | (ProduitFournisseurModel.date_fin >= on_date))))
        if offer is None: return None, None, None
        tariff = self.session.scalar(select(TarifFournisseurModel).where(TarifFournisseurModel.organisation_id == org, TarifFournisseurModel.offre_id == offer.id_offre, TarifFournisseurModel.date_debut <= on_date, (TarifFournisseurModel.date_fin.is_(None) | (TarifFournisseurModel.date_fin >= on_date))).order_by(TarifFournisseurModel.version.desc()))
        ug = self.session.scalar(select(RegleUGFournisseurModel).where(RegleUGFournisseurModel.organisation_id == org, RegleUGFournisseurModel.offre_id == offer.id_offre, RegleUGFournisseurModel.date_debut <= on_date, (RegleUGFournisseurModel.date_fin.is_(None) | (RegleUGFournisseurModel.date_fin >= on_date))).order_by(RegleUGFournisseurModel.version.desc()))
        return offer, tariff, ug

    def _last_purchase(self, org, supplier_id, pack_id, *, exclude_order_id=None, currency=None):
        stmt = select(LigneCommandeFournisseurModel, CommandeFournisseurModel).join(
            CommandeFournisseurModel,
            (CommandeFournisseurModel.id_commande == LigneCommandeFournisseurModel.commande_id)
            & (CommandeFournisseurModel.organisation_id == LigneCommandeFournisseurModel.organisation_id),
        ).where(
            LigneCommandeFournisseurModel.organisation_id == org,
            CommandeFournisseurModel.organisation_id == org,
            CommandeFournisseurModel.fournisseur_id == supplier_id,
            LigneCommandeFournisseurModel.conditionnement_id == pack_id,
            LigneCommandeFournisseurModel.prix_unitaire.is_not(None),
            CommandeFournisseurModel.statut.in_(("VALIDEE", "TRANSMISE")),
        )
        if currency:
            stmt = stmt.where(LigneCommandeFournisseurModel.devise == currency)
        if exclude_order_id is not None:
            stmt = stmt.where(CommandeFournisseurModel.id_commande != exclude_order_id)
        stmt = stmt.order_by(
            func.coalesce(CommandeFournisseurModel.transmise_le, CommandeFournisseurModel.validee_le, CommandeFournisseurModel.cree_le).desc(),
            LigneCommandeFournisseurModel.cree_le.desc(),
        ).limit(1)
        row = self.session.execute(stmt).first()
        return row if row else (None, None)

    def suggestion_ligne(self, org, site, order_id, pack_id):
        order = self._get(org, site, order_id)
        if order.statut != "EN_PREPARATION":
            raise ValueError("Les suggestions ne sont disponibles que pour un brouillon P6.")
        pack = self.session.scalar(select(ConditionnementModel).where(
            ConditionnementModel.id_conditionnement == pack_id,
            ConditionnementModel.organisation_id == org,
            ConditionnementModel.actif.is_(True),
        ))
        if pack is None:
            raise LookupError("Conditionnement introuvable dans cette organisation.")
        product, pack = self._product_pack(org, pack.produit_id, pack_id)
        offer, tariff, _ = self._offer(org, order.fournisseur_id, pack_id, date.today())
        configured_currency = self._configured_currency(org)
        target_currency = configured_currency or order.devise
        # Never convert a supplier tariff or historical purchase implicitly.
        if target_currency and tariff and tariff.devise != target_currency:
            tariff = None
        previous_line, previous_order = self._last_purchase(
            org, order.fournisseur_id, pack_id, exclude_order_id=order.id_commande,
            currency=target_currency,
        )
        active_price = Decimal(tariff.montant) if tariff else None
        purchase_price = Decimal(previous_line.prix_unitaire) if previous_line else None
        # Prefer the most recent firm purchase; fall back to the active supplier tariff.
        if purchase_price is not None:
            suggested, currency, source = purchase_price, previous_line.devise, "ACHAT_P6_PRECEDENT"
        elif active_price is not None:
            suggested, currency, source = active_price, tariff.devise, "TARIF_FOURNISSEUR_ACTIF"
        else:
            suggested, currency, source = Decimal("0.00"), None, "INCONNU"
        reference = (offer.reference_fournisseur if offer else None) or (
            (previous_line.instantane_commercial or {}).get("reference_fournisseur")
            or previous_line.reference_fournisseur_snapshot if previous_line else None
        )
        return {
            "produit_id": product.id_produit,
            "conditionnement_id": pack.id_conditionnement,
            "cip_interne": self._internal_cip(org, pack.id_conditionnement),
            "reference_fournisseur": reference,
            "prix_suggere": format(suggested, ".2f"),
            "devise": currency,
            "source_prix": source,
            "reference_commande_precedente": previous_order.reference if previous_order else None,
            "reference_commande_precedente_id": previous_order.id_commande if previous_order and source == "ACHAT_P6_PRECEDENT" else None,
            "association_existante": offer is not None,
            "prix_inconnu": source == "INCONNU",
            "devise_commande": target_currency,
            "configuration_devise_manquante": configured_currency is None,
        }

    def _configured_currency(self, org):
        row = self.session.get(OrganisationMonnaieModel, org)
        return row.devise_reference if row else None

    def _internal_cip(self, org, pack_id):
        from neosys_pharma.infrastructure.catalogue_models import ReferenceProduitModel
        return self.session.scalar(select(ReferenceProduitModel.valeur).where(
            ReferenceProduitModel.organisation_id == org,
            ReferenceProduitModel.conditionnement_id == pack_id,
            ReferenceProduitModel.type_reference == "CIP7",
            ReferenceProduitModel.actif.is_(True),
        ).order_by(ReferenceProduitModel.valeur).limit(1))

    def _event(self, order, action, actor, before, after, object_id=None, kind="COMMANDE", key=None):
        self.session.add(EvenementCommandeFournisseurModel(organisation_id=order.organisation_id, commande_id=order.id_commande, type_objet=kind, id_objet=object_id or order.id_commande, action=action, acteur_id=actor, avant=_json(before), apres=_json(after), cle_idempotence=key))

    def _new_order(self, org, site, supplier, actor, source_list=None, delivery=None, mode_approvisionnement="LOCAL"):
        if mode_approvisionnement not in {"LOCAL", "IMPORTATION"}:
            raise ValueError("Le mode d’approvisionnement doit être LOCAL ou IMPORTATION.")
        self._site(org, site); self._supplier(org, supplier)
        if source_list is not None:
            source = self.session.scalar(select(ListeCommandeModel).where(ListeCommandeModel.id_liste == source_list, ListeCommandeModel.organisation_id == org, ListeCommandeModel.site_id == site, ListeCommandeModel.statut == "EN_PREPARATION"))
            if source is None: raise LookupError("Liste de réapprovisionnement introuvable dans ce site ou non modifiable.")
        # The database uniqueness constraint remains the final concurrency guard.
        # The random suffix makes simultaneous client submissions independent of user input.
        day = date.today().strftime("%Y%m%d")
        reference = f"CF-{day}-{uuid4().hex[:20].upper()}"
        while self.session.scalar(select(CommandeFournisseurModel.id_commande).where(
            CommandeFournisseurModel.organisation_id == org,
            CommandeFournisseurModel.reference == reference,
        )):
            reference = f"CF-{day}-{uuid4().hex[:20].upper()}"
        order = CommandeFournisseurModel(id_commande=uuid4(), organisation_id=org, site_id=site, fournisseur_id=supplier, liste_source_id=source_list, reference=reference, devise=self._configured_currency(org), date_livraison_souhaitee=delivery, mode_approvisionnement=mode_approvisionnement, statut="EN_PREPARATION", cree_par=actor, revision=1)
        self.session.add(order); self.session.flush()
        self._event(order, "CREATION", actor, None, {"statut": order.statut, "fournisseur_id": supplier, "liste_source_id": source_list, "mode_approvisionnement": order.mode_approvisionnement})
        return order

    def creer_manuelle(self, org, site, data, actor):
        try:
            order = self._new_order(org, site, data["fournisseur_id"], actor, delivery=data.get("date_livraison_souhaitee"), mode_approvisionnement=data.get("mode_approvisionnement", "LOCAL"))
            self.session.commit()
            return self.detail(org, site, order.id_commande)
        except IntegrityError as exc:
            self.session.rollback(); raise ValueError("Référence déjà utilisée ou contrainte d’intégrité non satisfaite.") from exc

    def _allocation(self, org, source_line_id, lock=False):
        stmt = select(LigneListeCommandeModel).where(LigneListeCommandeModel.id_ligne == source_line_id, LigneListeCommandeModel.organisation_id == org)
        if lock: stmt = stmt.with_for_update()
        line = self.session.scalar(stmt)
        if line is None: raise LookupError("Ligne de réapprovisionnement introuvable.")
        orders = select(CommandeFournisseurModel.id_commande).where(CommandeFournisseurModel.organisation_id == org, CommandeFournisseurModel.statut.in_(ACTIVE_ALLOCATION_STATUSES))
        allocated = self.session.scalar(select(func.coalesce(func.sum(LigneCommandeFournisseurModel.quantite), 0)).where(LigneCommandeFournisseurModel.organisation_id == org, LigneCommandeFournisseurModel.source_ligne_id == source_line_id, LigneCommandeFournisseurModel.commande_id.in_(orders))) or 0
        original = self.session.scalar(select(func.min(LigneCommandeFournisseurModel.quantite_suggeree_initiale)).where(LigneCommandeFournisseurModel.organisation_id == org, LigneCommandeFournisseurModel.source_ligne_id == source_line_id))
        deleted_events=self.session.scalars(select(EvenementCommandeFournisseurModel).where(EvenementCommandeFournisseurModel.organisation_id==org,EvenementCommandeFournisseurModel.type_objet=="LIGNE",EvenementCommandeFournisseurModel.action=="SUPPRESSION_LIGNE")).all()
        deleted_suggestions=[int((event.avant or {}).get("quantite_suggeree_initiale")) for event in deleted_events if str((event.avant or {}).get("source_ligne_id"))==str(source_line_id) and (event.avant or {}).get("quantite_suggeree_initiale") is not None]
        if deleted_suggestions: original=min(([original] if original is not None else [])+deleted_suggestions)
        baseline = original if original is not None else line.quantite
        return line, baseline, allocated

    def _line_add(self, order, source_line_id, product_id, pack_id, qty, actor, deviation_price=None, deviation_reason=None, deviation_currency=None, deviation_allowed=False, suggestion=None, supplier_reference=None):
        product, pack = self._product_pack(order.organisation_id, product_id, pack_id)
        q = int(qty)
        if q < 1: raise ValueError("La quantité commandée doit être strictement positive.")
        source_list = None
        if source_line_id:
            src, baseline, allocated = self._allocation(order.organisation_id, source_line_id, lock=True)
            if src.liste_id != order.liste_source_id or src.produit_id != product_id or src.conditionnement_id != pack_id:
                raise ValueError("La ligne source ne correspond pas à cette commande.")
            if suggestion is None: suggestion = baseline
            if q + allocated > baseline: raise ValueError(f"Quantité supérieure au besoin restant ({max(0, baseline-allocated)}).")
            source_list = src.liste_id
        offer, tariff, ug = self._offer(order.organisation_id, order.fournisseur_id, pack_id, date.today())
        price, currency, tariff_id, tariff_version, ref = None, None, None, None, None
        price_source, previous_order_ref, previous_order_id = "INCONNU", None, None
        if offer:
            ref = offer.reference_fournisseur
            if tariff and (not order.devise or tariff.devise == order.devise):
                price, currency, tariff_id, tariff_version = Decimal(tariff.montant), tariff.devise, tariff.id_tarif, tariff.version
                price_source = "TARIF_FOURNISSEUR_ACTIF"
        previous_line, previous_order = self._last_purchase(
            order.organisation_id, order.fournisseur_id, pack_id, exclude_order_id=order.id_commande,
            currency=order.devise,
        )
        if previous_line is not None:
            price, currency = Decimal(previous_line.prix_unitaire), previous_line.devise
            price_source = "ACHAT_P6_PRECEDENT"
            previous_order_ref = previous_order.reference
            previous_order_id = previous_order.id_commande
            ref = ref or (previous_line.instantane_commercial or {}).get("reference_fournisseur") or previous_line.reference_fournisseur_snapshot
        if price is None:
            price = Decimal("0.00")
        if currency is None and order.devise:
            currency = order.devise
        reference_entered = supplier_reference is not None
        if reference_entered:
            ref = supplier_reference.strip() or None
        deviated = deviation_price is not None
        if deviated:
            if not deviation_allowed: raise PermissionError("La permission commande_fournisseur.prix_deroger est requise.")
            reason = (deviation_reason or "").strip()
            if not reason: raise ValueError("Un motif est obligatoire pour un prix dérogatoire.")
            price = Decimal(str(deviation_price)); currency = (deviation_currency or "").strip().upper()
            if len(currency) != 3 or not currency.isalpha(): raise ValueError("La devise ISO doit être fournie avec le prix dérogatoire.")
            if order.devise and currency != order.devise:
                raise ValueError("Le prix doit être saisi dans la devise configurée pour cette commande.")
        if price is not None:
            if not price.is_finite() or price < 0 or price.as_tuple().exponent < -2: raise ValueError("Prix invalide : deux décimales au maximum.")
            amount = (price * q).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else: amount = None
        ug_qty = quantite_ug(q, ug.quantite_achetee, ug.quantite_gratuite) if ug else 0
        snap = {"fournisseur_id": str(order.fournisseur_id), "offre_id": str(offer.id_offre) if offer else None, "reference_fournisseur": ref, "reference_fournisseur_saisie": reference_entered, "cip_fournisseur": offer.cip_fournisseur if offer else None, "cip_interne": self._internal_cip(order.organisation_id, pack_id), "designation_fournisseur": offer.designation_fournisseur if offer else None, "conditionnement_fournisseur": offer.conditionnement_fournisseur if offer else None, "tarif_id": str(tariff_id) if tariff_id else None, "tarif_version": tariff_version, "prix_unitaire": str(price) if price is not None else None, "devise": currency, "produit": product.nom, "conditionnement": pack.libelle, "regle_ug_id": str(ug.id_regle_ug) if ug else None, "prix_source": "SAISIE_MANUELLE" if deviated else price_source, "prix_source_suggestion": price_source if deviated else None, "prix_inconnu_initial": price_source == "INCONNU" and not deviated, "reference_commande_precedente": previous_order_ref, "reference_commande_precedente_id": str(previous_order_id) if previous_order_id else None}
        line = LigneCommandeFournisseurModel(id_ligne=uuid4(), organisation_id=order.organisation_id, commande_id=order.id_commande, produit_id=product_id, conditionnement_id=pack_id, quantite=q, prix_unitaire=price, devise=currency, montant_ligne=amount, tarif_id=tariff_id, tarif_version=tariff_version, prix_derogatoire=deviated, motif_derogation=deviation_reason.strip() if deviated else None, reference_fournisseur_snapshot=ref, quantite_ug_attendue=ug_qty, source_liste_id=source_list, source_ligne_id=source_line_id, quantite_suggeree_initiale=suggestion, instantane_commercial=snap)
        self.session.add(line); self.session.flush()
        self._event(order, "AJOUT_LIGNE", actor, None, {"quantite": q, "prix_unitaire": price, "montant_ligne": amount, "source_ligne_id": source_line_id}, line.id_ligne, "LIGNE")
        return line

    def creer_depuis_liste(self, org, site, data, actor, deviation_allowed=False):
        if not data.get("lignes"): raise ValueError("Sélectionnez au moins une ligne de réapprovisionnement.")
        try:
            order = self._new_order(org, site, data["fournisseur_id"], actor, data["liste_id"], data.get("date_livraison_souhaitee"), data.get("mode_approvisionnement", "LOCAL"))
            for row in data["lignes"]:
                src, baseline, allocated = self._allocation(org, row["source_ligne_id"], lock=True)
                quantity=row.get("quantite")
                if quantity is None: quantity=max(0,baseline-allocated)
                self._line_add(order, row["source_ligne_id"], src.produit_id, src.conditionnement_id, quantity, actor, deviation_price=row.get("prix_derogatoire"), deviation_reason=row.get("motif_derogation"), deviation_currency=row.get("devise_derogatoire"), deviation_allowed=deviation_allowed, suggestion=baseline)
            self._recalculate(order); self.session.commit()
            return self.detail(org, site, order.id_commande)
        except IntegrityError as exc:
            self.session.rollback(); raise ValueError("Ligne dupliquée ou contrainte d’intégrité non satisfaite.") from exc

    def _recalculate(self, order):
        lines = list(self.session.scalars(select(LigneCommandeFournisseurModel).where(LigneCommandeFournisseurModel.organisation_id == order.organisation_id, LigneCommandeFournisseurModel.commande_id == order.id_commande)))
        currencies = {line.devise for line in lines if line.devise}
        if len(currencies) > 1: raise ValueError("Une commande ne peut agréger plusieurs devises.")
        order.devise = next(iter(currencies), None) or self._configured_currency(order.organisation_id)
        has_unknown_price = any((line.instantane_commercial or {}).get("prix_inconnu_initial") for line in lines)
        order.total = sum((Decimal(line.montant_ligne) for line in lines if line.montant_ligne is not None), Decimal("0.00")) if lines and all(line.montant_ligne is not None for line in lines) and not has_unknown_price else None
        order.revision += 1; order.modifie_le = datetime.now(timezone.utc)

    def _supplier_event(self, org, supplier_id, kind, object_id, action, actor, before, after):
        self.session.add(EvenementFournisseurModel(
            id_evenement=uuid4(), organisation_id=org, fournisseur_id=supplier_id,
            type_objet=kind, id_objet=object_id, action=action, acteur_id=actor,
            avant=_json(before) if before is not None else None, apres=_json(after),
        ))

    def _persist_supplier_mapping(self, order, line, actor, offer, tariff, snapshot):
        """Record accepted supplier facts inside the order validation transaction."""
        today = date.today()
        reference_is_explicit = bool(snapshot.get("reference_fournisseur_saisie"))
        supplied_reference = (snapshot.get("reference_fournisseur") if reference_is_explicit else (snapshot.get("reference_fournisseur") or line.reference_fournisseur_snapshot))
        supplied_reference = supplied_reference.strip() or None if isinstance(supplied_reference, str) else None
        if offer is None:
            offer = self.session.scalar(select(ProduitFournisseurModel).where(
                ProduitFournisseurModel.organisation_id == order.organisation_id,
                ProduitFournisseurModel.fournisseur_id == order.fournisseur_id,
                ProduitFournisseurModel.conditionnement_id == line.conditionnement_id,
            ).with_for_update())
        if supplied_reference:
            collision = self.session.scalar(select(ProduitFournisseurModel.id_offre).where(
                ProduitFournisseurModel.organisation_id == order.organisation_id,
                ProduitFournisseurModel.fournisseur_id == order.fournisseur_id,
                func.lower(func.trim(ProduitFournisseurModel.reference_fournisseur)) == supplied_reference.lower(),
                ProduitFournisseurModel.reference_fournisseur.is_not(None),
                ProduitFournisseurModel.id_offre != offer.id_offre if offer else True,
            ).limit(1))
            if collision:
                raise ValueError("Cette référence fournisseur est déjà associée à un autre produit pour ce fournisseur.")

        unknown_placeholder = bool(snapshot.get("prix_inconnu_initial"))
        price = Decimal(line.prix_unitaire) if line.prix_unitaire is not None else None
        currency = (line.devise or order.devise or "").upper()
        persist_price = price is not None and bool(currency) and not unknown_placeholder
        if price == Decimal("0.00") and not line.prix_derogatoire:
            persist_price = False
        if persist_price and order.devise and currency != order.devise:
            raise ValueError("Le prix fournisseur doit utiliser la devise de la commande.")

        if offer is None and (supplied_reference or persist_price):
            offer = ProduitFournisseurModel(
                id_offre=uuid4(), organisation_id=order.organisation_id,
                fournisseur_id=order.fournisseur_id, produit_id=line.produit_id,
                conditionnement_id=line.conditionnement_id,
                reference_fournisseur=supplied_reference, date_debut=today,
                date_fin=None, actif=True,
            )
            self.session.add(offer)
            self.session.flush()
            self._supplier_event(order.organisation_id, order.fournisseur_id, "OFFRE", offer.id_offre,
                                 "CREATION", actor, None, {
                                     "reference_fournisseur": supplied_reference,
                                     "produit_id": line.produit_id,
                                     "conditionnement_id": line.conditionnement_id,
                                     "commande_source_id": order.id_commande, "date": today,
                                 })
        elif offer is not None and reference_is_explicit and offer.reference_fournisseur != supplied_reference:
            before = {"reference_fournisseur": offer.reference_fournisseur, "actif": offer.actif,
                      "date_debut": offer.date_debut, "date_fin": offer.date_fin}
            offer.reference_fournisseur = supplied_reference
            if not offer.actif or (offer.date_fin is not None and offer.date_fin < today):
                offer.actif = True
                offer.date_debut = today
                offer.date_fin = None
            offer.modifie_le = datetime.now(timezone.utc)
            self._supplier_event(order.organisation_id, order.fournisseur_id, "OFFRE", offer.id_offre,
                                 "MODIFICATION", actor, before, {
                                     "reference_fournisseur": supplied_reference,
                                     "actif": offer.actif, "date_debut": offer.date_debut,
                                     "date_fin": offer.date_fin,
                                     "commande_source_id": order.id_commande, "date": today,
                                 })
        elif offer is not None and (not offer.actif or (offer.date_fin is not None and offer.date_fin < today)):
            before = {"actif": offer.actif, "date_debut": offer.date_debut, "date_fin": offer.date_fin}
            offer.actif = True
            offer.date_debut = today
            offer.date_fin = None
            offer.modifie_le = datetime.now(timezone.utc)
            self._supplier_event(order.organisation_id, order.fournisseur_id, "OFFRE", offer.id_offre,
                                 "MODIFICATION", actor, before, {
                                     "actif": True, "date_debut": today, "date_fin": None,
                                     "commande_source_id": order.id_commande, "date": today,
                                 })

        if offer is None:
            return None, tariff
        current = self.session.scalar(select(TarifFournisseurModel).where(
            TarifFournisseurModel.organisation_id == order.organisation_id,
            TarifFournisseurModel.offre_id == offer.id_offre,
            TarifFournisseurModel.date_debut <= today,
            TarifFournisseurModel.date_fin.is_(None) | (TarifFournisseurModel.date_fin >= today),
        ).order_by(TarifFournisseurModel.version.desc()).with_for_update())
        if not persist_price:
            return offer, current or tariff
        if current and Decimal(current.montant) == price and current.devise == currency:
            return offer, current
        previous_version = self.session.scalar(select(func.max(TarifFournisseurModel.version)).where(
            TarifFournisseurModel.organisation_id == order.organisation_id,
            TarifFournisseurModel.offre_id == offer.id_offre,
        )) or 0
        before = None
        if current:
            before = {"montant": current.montant, "devise": current.devise, "version": current.version,
                      "date_debut": current.date_debut, "date_fin": current.date_fin}
            current.date_fin = today if current.date_debut >= today else today - timedelta(days=1)
            if current.date_fin < current.date_debut:
                current.date_fin = current.date_debut
        new_tariff = TarifFournisseurModel(
            id_tarif=uuid4(), organisation_id=order.organisation_id, offre_id=offer.id_offre,
            version=previous_version + 1, date_debut=today, date_fin=None,
            montant=price, devise=currency,
        )
        self.session.add(new_tariff)
        self.session.flush()
        self._supplier_event(order.organisation_id, order.fournisseur_id, "TARIF", new_tariff.id_tarif,
                             "CREATION" if current is None else "MODIFICATION", actor, before, {
                                 "montant": price, "devise": currency, "version": new_tariff.version,
                                 "date_debut": today, "date_fin": None,
                                 "commande_source_id": order.id_commande, "date": today,
                             })
        return offer, new_tariff

    def ajouter_ligne(self, org, site, order_id, data, actor, deviation_allowed=False):
        order = self._get(org, site, order_id, lock=True); self._draft(order)
        try:
            line = self._line_add(order, data.get("source_ligne_id"), data["produit_id"], data["conditionnement_id"], data["quantite"], actor, data.get("prix_derogatoire"), data.get("motif_derogation"), data.get("devise_derogatoire"), deviation_allowed, data.get("quantite_suggeree_initiale"), data.get("reference_fournisseur"))
            self._recalculate(order); self.session.commit(); return self.detail(org, site, order_id)
        except IntegrityError as exc:
            self.session.rollback(); raise ValueError("Ce conditionnement existe déjà dans la commande.") from exc

    def _get(self, org, site, order_id, lock=False):
        self._site(org, site)
        stmt = select(CommandeFournisseurModel).where(CommandeFournisseurModel.id_commande == order_id, CommandeFournisseurModel.organisation_id == org, CommandeFournisseurModel.site_id == site)
        if lock: stmt = stmt.with_for_update()
        row = self.session.scalar(stmt)
        if row is None: raise LookupError("Commande introuvable dans ce site.")
        return row

    @staticmethod
    def _draft(order):
        if order.statut != "EN_PREPARATION": raise ValueError("Seule une commande en préparation peut être modifiée.")
        if (order.instantane_commercial or {}).get("workflow_l10", {}).get("role") == "DEMANDE_PRIX":
            raise ValueError("Cette commande est une demande de prix historisée; ses lignes et quantités ne peuvent plus être modifiées.")
        if order.source_decision_id is not None:
            raise ValueError("Cette commande provient d'une décision fournisseur acceptée; son contenu commercial est verrouillé avant validation P6.")

    def modifier_ligne(self, org, site, order_id, line_id, data, actor):
        order = self._get(org, site, order_id, lock=True); self._draft(order)
        line = self.session.scalar(select(LigneCommandeFournisseurModel).where(LigneCommandeFournisseurModel.id_ligne == line_id, LigneCommandeFournisseurModel.commande_id == order_id, LigneCommandeFournisseurModel.organisation_id == org).with_for_update())
        if line is None: raise LookupError("Ligne de commande introuvable.")
        before = {"quantite": line.quantite, "prix_unitaire": line.prix_unitaire, "reference_fournisseur": line.reference_fournisseur_snapshot}
        if "quantite" in data:
            qty = int(data["quantite"])
            if qty < 1: raise ValueError("La quantité doit être positive.")
            if line.source_ligne_id:
                _, baseline, allocated = self._allocation(org, line.source_ligne_id, lock=True)
                other = max(0, allocated-line.quantite)
                if qty + other > baseline: raise ValueError("La quantité dépasse le besoin restant de la liste.")
            line.quantite = qty
            _, _, rule=self._offer(org,order.fournisseur_id,line.conditionnement_id,date.today())
            line.quantite_ug_attendue=quantite_ug(qty,rule.quantite_achetee,rule.quantite_gratuite) if rule else 0
        price = Decimal(str(data["prix_derogatoire"])) if data.get("prix_derogatoire") is not None else line.prix_unitaire
        if data.get("prix_derogatoire") is not None:
            if not (data.get("motif_derogation") or "").strip(): raise ValueError("Un motif est obligatoire pour un prix dérogatoire.")
            line.prix_derogatoire = True; line.motif_derogation = data["motif_derogation"].strip()
            currency=(data.get("devise_derogatoire") or "").strip().upper()
            if len(currency)!=3 or not currency.isalpha(): raise ValueError("La devise ISO doit être fournie avec le prix dérogatoire.")
            if order.devise and currency != order.devise: raise ValueError("Le prix doit être saisi dans la devise configurée pour cette commande.")
            line.devise=currency
        if price is not None:
            if price < 0 or price.as_tuple().exponent < -2: raise ValueError("Prix invalide.")
            line.prix_unitaire = price; line.montant_ligne = (price*line.quantite).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            snapshot=dict(line.instantane_commercial or {})
            snapshot.update({"prix_unitaire":str(price),"devise":line.devise,"prix_derogatoire":line.prix_derogatoire,"motif_derogation":line.motif_derogation,"prix_source":"SAISIE_MANUELLE","prix_source_suggestion":snapshot.get("prix_source_suggestion") or snapshot.get("prix_source"),"prix_inconnu_initial":False})
            line.instantane_commercial=snapshot
        if "reference_fournisseur" in data:
            reference = str(data["reference_fournisseur"] or "").strip() or None
            line.reference_fournisseur_snapshot = reference
            snapshot = dict(line.instantane_commercial or {})
            snapshot["reference_fournisseur"] = reference
            snapshot["reference_fournisseur_saisie"] = True
            line.instantane_commercial = snapshot
        self._event(order, "MODIFICATION_LIGNE", actor, before, {"quantite": line.quantite, "prix_unitaire": line.prix_unitaire, "reference_fournisseur": line.reference_fournisseur_snapshot}, line.id_ligne, "LIGNE")
        self._recalculate(order); self.session.commit(); return self.detail(org, site, order_id)

    def supprimer_ligne(self, org, site, order_id, line_id, actor):
        order = self._get(org, site, order_id, lock=True); self._draft(order)
        line = self.session.scalar(select(LigneCommandeFournisseurModel).where(LigneCommandeFournisseurModel.id_ligne == line_id, LigneCommandeFournisseurModel.commande_id == order_id, LigneCommandeFournisseurModel.organisation_id == org).with_for_update())
        if line is None: raise LookupError("Ligne de commande introuvable.")
        self._event(order, "SUPPRESSION_LIGNE", actor, {"quantite": line.quantite, "source_ligne_id": line.source_ligne_id, "quantite_suggeree_initiale":line.quantite_suggeree_initiale}, {"supprimee": True}, line.id_ligne, "LIGNE")
        self.session.delete(line); self._recalculate(order); self.session.commit(); return self.detail(org, site, order_id)

    def lister(self, org, site, statut=None, q=None, fournisseur_id=None):
        self._site(org, site)
        stmt = select(CommandeFournisseurModel, FournisseurModel, SiteModel).join(FournisseurModel, (FournisseurModel.id_fournisseur == CommandeFournisseurModel.fournisseur_id) & (FournisseurModel.organisation_id == CommandeFournisseurModel.organisation_id)).join(SiteModel, (SiteModel.id_site == CommandeFournisseurModel.site_id) & (SiteModel.organisation_id == CommandeFournisseurModel.organisation_id)).where(CommandeFournisseurModel.organisation_id == org, CommandeFournisseurModel.site_id == site)
        if statut: stmt = stmt.where(CommandeFournisseurModel.statut == statut)
        if q: stmt = stmt.where(CommandeFournisseurModel.reference.ilike(f"%{q}%"))
        if fournisseur_id: stmt=stmt.where(CommandeFournisseurModel.fournisseur_id==fournisseur_id)
        return [{"id_commande": o.id_commande, "reference": o.reference, "statut": o.statut, "mode_approvisionnement": o.mode_approvisionnement, "fournisseur_id": o.fournisseur_id, "fournisseur_nom": s.nom, "site_id":site.id_site,"site_code":site.code,"site_nom":site.nom,"total": o.total, "devise": o.devise, "cree_le": o.cree_le, "revision": o.revision} for o,s,site in self.session.execute(stmt.order_by(CommandeFournisseurModel.cree_le.desc()))]

    def detail(self, org, site, order_id):
        order = self._get(org, site, order_id)
        supplier = self._supplier(org, order.fournisseur_id, active_only=False)
        lines = []
        for line in self.session.scalars(select(LigneCommandeFournisseurModel).where(LigneCommandeFournisseurModel.organisation_id == org, LigneCommandeFournisseurModel.commande_id == order_id).order_by(LigneCommandeFournisseurModel.cree_le)):
            product, pack = self._product_pack(org, line.produit_id, line.conditionnement_id)
            lines.append({"id_ligne": line.id_ligne, "produit_id": line.produit_id, "produit_nom": product.nom, "conditionnement_id": line.conditionnement_id, "conditionnement_nom": pack.libelle, "quantite": line.quantite, "prix_unitaire": line.prix_unitaire, "devise": line.devise, "montant_ligne": line.montant_ligne, "reference_fournisseur": line.reference_fournisseur_snapshot, "quantite_ug_attendue": line.quantite_ug_attendue, "quantite_totale_attendue": line.quantite+(line.quantite_ug_attendue or 0), "prix_derogatoire": line.prix_derogatoire, "motif_derogation": line.motif_derogation, "source_ligne_id": line.source_ligne_id, "quantite_suggeree_initiale": line.quantite_suggeree_initiale, "instantane_commercial": line.instantane_commercial})
        events = list(self.session.scalars(select(EvenementCommandeFournisseurModel).where(EvenementCommandeFournisseurModel.organisation_id == org, EvenementCommandeFournisseurModel.commande_id == order_id).order_by(EvenementCommandeFournisseurModel.cree_le)))
        actor_ids = {event.acteur_id for event in events if event.acteur_id}
        actor_rows = self.session.execute(
            select(UtilisateurModel.id_utilisateur, UtilisateurModel.nom,
                   UtilisateurModel.identifiant, RoleModel.nom)
            .select_from(UtilisateurModel)
            .outerjoin(AffectationSiteModel, and_(
                AffectationSiteModel.utilisateur_id == UtilisateurModel.id_utilisateur,
                AffectationSiteModel.organisation_id == org,
                AffectationSiteModel.site_id == site,
                AffectationSiteModel.actif.is_(True),
                AffectationSiteModel.date_debut <= date.today(),
                (AffectationSiteModel.date_fin.is_(None) | (AffectationSiteModel.date_fin >= date.today())),
            ))
            .outerjoin(AffectationRoleModel, and_(
                AffectationRoleModel.affectation_site_id == AffectationSiteModel.id_affectation_site,
                AffectationRoleModel.organisation_id == org,
            ))
            .outerjoin(RoleModel, and_(RoleModel.id_role == AffectationRoleModel.role_id,
                                       RoleModel.actif.is_(True)))
            .where(UtilisateurModel.organisation_id == org,
                   UtilisateurModel.id_utilisateur.in_(actor_ids))
            .order_by(UtilisateurModel.id_utilisateur, RoleModel.nom)
        ).all() if actor_ids else []
        actors = {}
        for actor_id, actor_name, actor_identifier, actor_role in actor_rows:
            actors.setdefault(actor_id, {"acteur_nom": actor_name,
                                         "acteur_identifiant": actor_identifier,
                                         "acteur_role": actor_role})
        history = []
        for event in events:
            identity = actors.get(event.acteur_id, {})
            history.append({"action": event.action, "id_objet": event.id_objet,
                            "type_objet": event.type_objet, "acteur_id": event.acteur_id,
                            "acteur_nom": identity.get("acteur_nom"),
                            "acteur_identifiant": identity.get("acteur_identifiant"),
                            "acteur_role": identity.get("acteur_role"),
                            "avant": event.avant, "apres": event.apres,
                            "cree_le": event.cree_le})
        return {"id_commande": order.id_commande, "organisation_id": org, "site_id": site, "fournisseur_id": order.fournisseur_id, "fournisseur_nom": supplier.nom, "liste_source_id": order.liste_source_id, "reference": order.reference, "statut": order.statut, "mode_approvisionnement": order.mode_approvisionnement, "date_livraison_souhaitee": order.date_livraison_souhaitee, "total": order.total, "devise": order.devise, "configuration_devise_manquante": self._configured_currency(org) is None, "revision": order.revision, "source_decision_id": order.source_decision_id, "instantane_commercial": order.instantane_commercial, "conditions_applicables": order.instantane_commercial.get("conditions") if order.instantane_commercial else self._conditions_snapshot(org,order.fournisseur_id,date.today()), "validee_par": order.validee_par, "validee_le": order.validee_le, "transmise_par": order.transmise_par, "transmise_le": order.transmise_le, "reference_externe": order.reference_externe, "annulee_par": order.annulee_par, "annulee_le": order.annulee_le, "motif_annulation": order.motif_annulation, "lignes": lines, "historique": history}

    def preparer_liste(self, org, site, list_id):
        self._site(org, site)
        source = self.session.scalar(select(ListeCommandeModel).where(ListeCommandeModel.id_liste == list_id, ListeCommandeModel.organisation_id == org, ListeCommandeModel.site_id == site, ListeCommandeModel.statut == "EN_PREPARATION"))
        if source is None: raise LookupError("Liste de réapprovisionnement introuvable.")
        rows=[]
        for line in self.session.scalars(select(LigneListeCommandeModel).where(LigneListeCommandeModel.organisation_id == org, LigneListeCommandeModel.liste_id == list_id)):
            product, pack = self._product_pack(org, line.produit_id, line.conditionnement_id)
            _, baseline, allocated = self._allocation(org, line.id_ligne)
            rows.append({"source_ligne_id": line.id_ligne, "produit_id": line.produit_id, "produit_nom": product.nom, "conditionnement_id": pack.id_conditionnement, "conditionnement_nom": pack.libelle, "quantite_suggeree_initiale": baseline, "quantite_allouee": allocated, "quantite_restante": max(0, baseline-allocated)})
        return {"id_liste": source.id_liste, "nom": source.nom, "lignes": rows}

    def supprimer_commande(self, org, site, order_id, actor):
        raise ValueError("Une commande ne se supprime pas : annulez-la avec un motif traçable.")

    def modifier_entete(self, org, site, order_id, data, actor):
        order=self._get(org,site,order_id,lock=True); self._draft(order)
        before={"reference":order.reference,"date_livraison_souhaitee":order.date_livraison_souhaitee}
        if "reference" in data and data["reference"] != order.reference:
            raise ValueError("La référence interne est attribuée automatiquement et ne peut pas être modifiée.")
        if "date_livraison_souhaitee" in data: order.date_livraison_souhaitee=data["date_livraison_souhaitee"]
        order.revision+=1; order.modifie_le=datetime.now(timezone.utc)
        self._event(order,"MODIFICATION_ENTETE",actor,before,{"reference":order.reference,"date_livraison_souhaitee":order.date_livraison_souhaitee})
        self.session.commit(); return self.detail(org,site,order_id)

    def modifier_mode_approvisionnement(self, org, site, order_id, mode, actor):
        if mode not in {"LOCAL", "IMPORTATION"}:
            raise ValueError("Le mode d’approvisionnement doit être LOCAL ou IMPORTATION.")
        order = self._get(org, site, order_id, lock=True)
        self._draft(order)
        if (order.instantane_commercial or {}).get("workflow_l10"):
            raise ValueError("Le mode d’approvisionnement ne peut plus changer après le démarrage de la demande de prix.")
        before = order.mode_approvisionnement
        if before == mode:
            return self.detail(org, site, order_id)
        order.mode_approvisionnement = mode
        order.revision += 1
        order.modifie_le = datetime.now(timezone.utc)
        self._event(order, "MODE_APPROVISIONNEMENT_MODIFIE", actor,
                    {"mode_approvisionnement": before},
                    {"mode_approvisionnement": mode, "revision": order.revision})
        self.session.commit()
        return self.detail(org, site, order_id)

    def _conditions_snapshot(self, org, supplier_id, on_date):
        row = self.session.scalar(select(ConditionsCommercialesFournisseurModel).where(ConditionsCommercialesFournisseurModel.organisation_id == org, ConditionsCommercialesFournisseurModel.fournisseur_id == supplier_id, ConditionsCommercialesFournisseurModel.date_debut <= on_date, (ConditionsCommercialesFournisseurModel.date_fin.is_(None) | (ConditionsCommercialesFournisseurModel.date_fin >= on_date))).order_by(ConditionsCommercialesFournisseurModel.version.desc()))
        return {"id_conditions": str(row.id_conditions), "version": row.version, "conditions": row.conditions, "reference_document": row.reference_document, "date_debut": row.date_debut.isoformat(), "date_fin": row.date_fin.isoformat() if row.date_fin else None} if row else None

    def transition(self, org, site, order_id, actor, action, data=None, key=None):
        data = data or {}
        if action == "valider":
            # Match P2 catalogue writes: organization first, then resource rows.
            # The lock is held through eligibility, snapshots, status and commit.
            self._lock_validation_scope(org)
        order = self._get(org, site, order_id, lock=True)
        target = {"valider": "VALIDEE", "transmettre": "TRANSMISE", "annuler": "ANNULEE"}[action]
        if order.statut == target:
            return self.detail(org, site, order_id)
        permitted = {
            "valider": {"EN_PREPARATION"},
            "transmettre": {"VALIDEE"},
            "annuler": {"EN_PREPARATION", "VALIDEE"},
        }
        if action == "annuler" and order.statut == "TRANSMISE":
            raise ValueError("L’annulation après transmission exige le contrôle de réception P7, indisponible dans P6-03.")
        if order.statut not in permitted[action]:
            raise ValueError(f"Transition {order.statut} vers {target} interdite.")
        before = {"statut": order.statut, "revision": order.revision}

        if action == "valider":
            try:
                if (order.instantane_commercial or {}).get("workflow_l10", {}).get("role") == "DEMANDE_PRIX":
                    raise ValueError("Cette commande est une demande de prix non ferme. Validez la proposition fournisseur dans le parcours Commandes fournisseurs pour créer une commande ferme.")
                lines = list(self.session.scalars(select(LigneCommandeFournisseurModel).where(
                    LigneCommandeFournisseurModel.organisation_id == org,
                    LigneCommandeFournisseurModel.commande_id == order_id,
                ).with_for_update()))
                if not lines:
                    raise ValueError("Une commande sans ligne ne peut être validée.")
                qualification = CatalogueQualificationService(self.session)
                for line in lines:
                    result = qualification.admissibility(
                        line.produit_id, line.conditionnement_id, org,
                        OperationAdmissibilite.COMMANDE_FOURNISSEUR_NORMALE,
                        lock=True,
                    )
                    if not result["admissible"]:
                        details = "; ".join(reason["message"] for reason in result["motifs"])
                        raise ValueError(
                            f"Commande fournisseur normale non admissible pour le produit "
                            f"{line.produit_id} et le conditionnement {line.conditionnement_id} : {details}"
                        )
                self._recalculate(order)
                if any(line.prix_unitaire is None or line.montant_ligne is None or not line.devise for line in lines):
                    raise ValueError("Chaque ligne doit disposer d’un tarif fournisseur ou d’un prix autorisé avant validation.")
                for line in lines:
                    offer, tariff, ug = self._offer(org, order.fournisseur_id, line.conditionnement_id, date.today())
                    snapshot = dict(line.instantane_commercial or {})
                    l10_snapshot = snapshot.get("provenance") == "L10_PROFORMA_ACCEPTÉE"
                    if snapshot.get("prix_inconnu_initial") and not l10_snapshot:
                        raise ValueError("Le prix initial est inconnu. Acceptez une proforma ou saisissez un prix autorisé avant validation.")
                    if not l10_snapshot and not line.prix_derogatoire and (tariff is None or line.tarif_id != tariff.id_tarif):
                        if snapshot.get("prix_source") == "ACHAT_P6_PRECEDENT":
                            prior_line, prior_order = self._last_purchase(org, order.fournisseur_id, line.conditionnement_id, exclude_order_id=order.id_commande, currency=order.devise)
                            if prior_line is None or str(prior_order.id_commande) != snapshot.get("reference_commande_precedente_id") or Decimal(prior_line.prix_unitaire) != Decimal(line.prix_unitaire) or prior_line.devise != line.devise:
                                raise ValueError("Le dernier prix d’achat connu a changé. Actualisez la ligne avant validation.")
                        else:
                            raise ValueError("Un tarif a changé ou expiré. Actualisez la ligne avant validation.")
                    # L10's accepted supplier proposal is the commercial source of truth
                    # for these lines. Do not replace its free quantity or supplier
                    # identifiers with today's P6 association/bonus rule at validation.
                    if l10_snapshot:
                        line.quantite_ug_attendue = int(
                            snapshot.get("quantite_gratuite", line.quantite_ug_attendue or 0)
                        )
                    else:
                        line.quantite_ug_attendue = quantite_ug(line.quantite, ug.quantite_achetee, ug.quantite_gratuite) if ug else 0
                    product, pack = self._product_pack(org, line.produit_id, line.conditionnement_id)
                    offer, tariff = self._persist_supplier_mapping(order, line, actor, offer, tariff, snapshot)
                    line.tarif_id = tariff.id_tarif if tariff else None
                    line.tarif_version = tariff.version if tariff else None
                    snapshot["reference_fournisseur"] = snapshot.get("reference_fournisseur") or line.reference_fournisseur_snapshot
                    snapshot.update({
                        "fournisseur_id": str(order.fournisseur_id),
                        "offre_id": str(offer.id_offre) if offer else None,
                        "reference_fournisseur": (
                            snapshot.get("reference_fournisseur")
                            if snapshot.get("reference_fournisseur_saisie")
                            else (snapshot.get("reference_fournisseur") or line.reference_fournisseur_snapshot)
                            if l10_snapshot or line.reference_fournisseur_snapshot
                            else offer.reference_fournisseur if offer else None
                        ),
                        "cip_fournisseur": (
                            snapshot.get("cip_fournisseur") if l10_snapshot
                            else offer.cip_fournisseur if offer else None
                        ),
                        "designation_fournisseur": (
                            snapshot.get("designation_fournisseur") if l10_snapshot
                            else offer.designation_fournisseur if offer else None
                        ),
                        "conditionnement_fournisseur": (
                            snapshot.get("conditionnement_fournisseur") if l10_snapshot
                            else offer.conditionnement_fournisseur if offer else None
                        ),
                        "produit": product.nom,
                        "conditionnement": pack.libelle,
                        "quantite_payante": line.quantite,
                        "prix_unitaire": str(line.prix_unitaire),
                        "devise": line.devise,
                        "montant_ligne": str(line.montant_ligne),
                        "tarif_id": str(tariff.id_tarif) if tariff else None,
                        "tarif_version": tariff.version if tariff else None,
                        "regle_ug_id": snapshot.get("regle_ug_id") if l10_snapshot else str(ug.id_regle_ug) if ug else None,
                        "quantite_ug_attendue": line.quantite_ug_attendue,
                        "quantite_totale_attendue": line.quantite + line.quantite_ug_attendue,
                        "prix_derogatoire": line.prix_derogatoire,
                        "motif_derogation": line.motif_derogation,
                    })
                    line.instantane_commercial = snapshot

                # The PostgreSQL line trigger requires the parent to remain a draft while
                # validation finalizes line snapshots. Keep this flush in the same transaction.
                self.session.flush()

                order.validee_par = actor
                order.validee_le = datetime.now(timezone.utc)
                order.instantane_commercial = {
                    "workflow_l10": (order.instantane_commercial or {}).get("workflow_l10"),
                    "workflow_l10_origin": (order.instantane_commercial or {}).get("workflow_l10_origin"),
                    "date_validation": date.today().isoformat(),
                    "fournisseur": {"id": str(order.fournisseur_id), "nom": self._supplier(org, order.fournisseur_id).nom},
                    "conditions": self._conditions_snapshot(org, order.fournisseur_id, date.today()),
                    "lignes": [_json(line.instantane_commercial) for line in lines],
                    "total": str(order.total) if order.total is not None else None,
                    "devise": order.devise,
                }
                order.statut = target
                order.revision += 1
                order.modifie_le = datetime.now(timezone.utc)
                self._event(order, target, actor, before, {
                    "statut": target,
                    "motif": order.motif_annulation,
                    "reference_externe": order.reference_externe,
                }, key=key)
                self.session.commit()
            except Exception:
                self.session.rollback()
                raise
            return self.detail(org, site, order_id)

        if action == "transmettre":
            reference = (data.get("reference_externe") or "").strip()
            if not data.get("attestation") or not reference:
                raise ValueError("Confirmez la transmission manuelle et saisissez la référence externe.")
            order.transmise_par = actor
            order.transmise_le = datetime.now(timezone.utc)
            order.reference_externe = reference
        else:
            reason = (data.get("motif") or "").strip()
            if not reason:
                raise ValueError("Un motif d’annulation est obligatoire.")
            order.annulee_par = actor
            order.annulee_le = datetime.now(timezone.utc)
            order.motif_annulation = reason
        order.statut = target
        order.revision += 1
        order.modifie_le = datetime.now(timezone.utc)
        self._event(order, target, actor, before, {
            "statut": target,
            "motif": order.motif_annulation,
            "reference_externe": order.reference_externe,
        }, key=key)
        self.session.commit()
        return self.detail(org, site, order_id)
