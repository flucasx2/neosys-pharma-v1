from dataclasses import asdict
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from neosys_pharma.domain.fournisseurs import ConditionsCommercialesFournisseur, Fournisseur, ProduitFournisseur, RegleUGFournisseur, TarifFournisseur
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel, ReferenceProduitModel
from neosys_pharma.infrastructure.fournisseurs_models import ConditionsCommercialesFournisseurModel, FournisseurModel, ProduitFournisseurModel, RegleUGFournisseurModel, TarifFournisseurModel
from neosys_pharma.infrastructure.fournisseurs_repository import SqlAlchemyFournisseursRepository


_UNSET = object()


class FournisseursService:
    def __init__(self, session):
        self.session = session
        self.repo = SqlAlchemyFournisseursRepository(session)

    def lister(self, organisation_id, recherche=None, actif=None):
        return self.repo.lister_fournisseurs(organisation_id, recherche, actif)

    def obtenir(self, organisation_id, fournisseur_id):
        item = self.repo.fournisseur(fournisseur_id, organisation_id)
        if item is None:
            raise LookupError("Fournisseur introuvable dans cette organisation.")
        return item

    def detail(self, organisation_id, fournisseur_id):
        item = self.obtenir(organisation_id, fournisseur_id)
        conditions = self.repo.conditions(fournisseur_id, organisation_id)
        offers = self.repo.offres(fournisseur_id, organisation_id)
        return item, conditions, [self._offre_detail(o) for o in offers], self.repo.evenements(fournisseur_id, organisation_id)

    def _offre_detail(self, offer):
        product = self.session.get(ProduitModel, offer.produit_id)
        packaging = self.session.get(ConditionnementModel, offer.conditionnement_id)
        return {"offre": offer, "produit_nom": product.nom if product else "Produit indisponible", "conditionnement_nom": packaging.libelle if packaging else "Conditionnement indisponible", "tarifs": self.repo.historique_tarifs(offer.id_offre, offer.organisation_id), "regles_ug": self.repo.historique_ug(offer.id_offre, offer.organisation_id)}

    def creer(self, organisation_id, data, acteur_id):
        item = Fournisseur(organisation_id=organisation_id, **data)
        if self.repo.fournisseur_par_code(item.code, organisation_id):
            raise ValueError("Ce code fournisseur existe déjà dans l’organisation.")
        model = FournisseurModel(**asdict(item))
        try:
            self.session.add(model)
            self.session.flush()
            self.repo.ajouter_evenement(item.id_fournisseur, organisation_id, "FOURNISSEUR", item.id_fournisseur, "CREATION", acteur_id, None, self._snapshot(model))
            self.session.commit()
            self.session.refresh(model)
            return model
        except IntegrityError as exc:
            self.session.rollback()
            raise ValueError("Ce code fournisseur existe déjà dans l’organisation.") from exc

    def modifier(self, organisation_id, fournisseur_id, data, acteur_id):
        model = self.obtenir(organisation_id, fournisseur_id)
        item = Fournisseur(organisation_id=organisation_id, id_fournisseur=fournisseur_id, **data)
        duplicate = self.repo.fournisseur_par_code(item.code, organisation_id)
        if duplicate and duplicate.id_fournisseur != fournisseur_id:
            raise ValueError("Ce code fournisseur existe déjà dans l’organisation.")
        before = self._snapshot(model)
        after = asdict(item)
        changed = {key: value for key, value in after.items() if getattr(model, key) != value}
        if not changed:
            return model
        for key, value in changed.items():
            setattr(model, key, value)
        model.revision += 1
        try:
            self.repo.ajouter_evenement(fournisseur_id, organisation_id, "FOURNISSEUR", fournisseur_id, "MODIFICATION", acteur_id, before, self._snapshot(model))
            self.session.commit()
            self.session.refresh(model)
            return model
        except IntegrityError as exc:
            self.session.rollback()
            raise ValueError("Modification refusée : vérifiez le code fournisseur.") from exc

    def ajouter_conditions(self, organisation_id, fournisseur_id, data, acteur_id):
        fournisseur = self.obtenir(organisation_id, fournisseur_id)
        version = self.repo.prochaine_version(ConditionsCommercialesFournisseurModel, ConditionsCommercialesFournisseurModel.version, fournisseur_id)
        item = ConditionsCommercialesFournisseur(organisation_id=organisation_id, fournisseur_id=fournisseur_id, version=version, **data)
        model = ConditionsCommercialesFournisseurModel(**asdict(item))
        return self._append(model, fournisseur, "CONDITIONS", item.id_conditions, acteur_id, asdict(item))

    def produits_catalogue(self, organisation_id):
        products = list(self.session.scalars(select(ProduitModel).where(ProduitModel.organisation_id == organisation_id, ProduitModel.actif.is_(True)).order_by(ProduitModel.nom)))
        result = []
        for product in products:
            packs = list(self.session.scalars(select(ConditionnementModel).where(ConditionnementModel.organisation_id == organisation_id, ConditionnementModel.produit_id == product.id_produit, ConditionnementModel.actif.is_(True)).order_by(ConditionnementModel.libelle)))
            if packs:
                pack_ids = [pack.id_conditionnement for pack in packs]
                references = list(self.session.execute(select(ReferenceProduitModel.conditionnement_id, ReferenceProduitModel.type_reference, ReferenceProduitModel.valeur).where(ReferenceProduitModel.organisation_id == organisation_id, ReferenceProduitModel.conditionnement_id.in_(pack_ids), ReferenceProduitModel.actif.is_(True)).order_by(ReferenceProduitModel.type_reference, ReferenceProduitModel.valeur)))
                references_by_pack = {}
                for conditionnement_id, type_reference, valeur in references:
                    references_by_pack.setdefault(conditionnement_id, []).append({"type_reference": type_reference, "valeur": valeur})
                result.append({"id_produit": product.id_produit, "nom": product.nom, "conditionnements": [{"id_conditionnement": pack.id_conditionnement, "libelle": pack.libelle, "code": pack.code, "references": references_by_pack.get(pack.id_conditionnement, [])} for pack in packs]})
        return result

    def associer_produit(self, organisation_id, fournisseur_id, data, acteur_id, *, commit=True):
        supplier = self.obtenir(organisation_id, fournisseur_id)
        if not supplier.actif:
            raise ValueError("Réactivez le fournisseur avant d’ajouter une offre.")
        item = ProduitFournisseur(organisation_id=organisation_id, fournisseur_id=fournisseur_id, **data)
        product = self.session.scalar(select(ProduitModel).where(ProduitModel.id_produit == item.produit_id, ProduitModel.organisation_id == organisation_id, ProduitModel.actif.is_(True)))
        pack = self.session.scalar(select(ConditionnementModel).where(ConditionnementModel.id_conditionnement == item.conditionnement_id, ConditionnementModel.produit_id == item.produit_id, ConditionnementModel.organisation_id == organisation_id, ConditionnementModel.actif.is_(True)))
        if product is None or pack is None:
            raise LookupError("Sélectionnez un produit et un conditionnement actifs de cette organisation.")
        model = ProduitFournisseurModel(**asdict(item))
        return self._append(model, supplier, "OFFRE", item.id_offre, acteur_id, {**asdict(item), "produit_nom": product.nom, "conditionnement_nom": pack.libelle}, commit=commit)

    def modifier_offre(self, organisation_id, fournisseur_id, offre_id, reference_fournisseur, date_debut, date_fin, actif, acteur_id, cip_fournisseur=_UNSET, designation_fournisseur=_UNSET, conditionnement_fournisseur=_UNSET):
        supplier = self.obtenir(organisation_id, fournisseur_id)
        model = self.session.scalar(select(ProduitFournisseurModel).where(ProduitFournisseurModel.id_offre == offre_id, ProduitFournisseurModel.fournisseur_id == fournisseur_id, ProduitFournisseurModel.organisation_id == organisation_id))
        if model is None:
            raise LookupError("Offre fournisseur introuvable.")
        item = ProduitFournisseur(organisation_id=organisation_id, fournisseur_id=fournisseur_id, produit_id=model.produit_id, conditionnement_id=model.conditionnement_id, id_offre=offre_id, reference_fournisseur=reference_fournisseur, cip_fournisseur=model.cip_fournisseur if cip_fournisseur is _UNSET else cip_fournisseur, designation_fournisseur=model.designation_fournisseur if designation_fournisseur is _UNSET else designation_fournisseur, conditionnement_fournisseur=model.conditionnement_fournisseur if conditionnement_fournisseur is _UNSET else conditionnement_fournisseur, date_debut=date_debut, date_fin=date_fin, actif=actif)
        before = {k: getattr(model, k) for k in ("reference_fournisseur", "cip_fournisseur", "designation_fournisseur", "conditionnement_fournisseur", "date_debut", "date_fin", "actif")}
        after = {k: getattr(item, k) for k in before}
        if before == after:
            return model
        for key, value in after.items(): setattr(model, key, value)
        return self._append(model, supplier, "OFFRE", offre_id, acteur_id, after, before, commit_model=False)

    def ajouter_tarif(self, organisation_id, fournisseur_id, offre_id, data, acteur_id, *, commit=True):
        supplier, offer = self._obtenir_offre(organisation_id, fournisseur_id, offre_id)
        version = self.repo.prochaine_version(TarifFournisseurModel, TarifFournisseurModel.version, offre_id)
        item = TarifFournisseur(organisation_id=organisation_id, offre_id=offre_id, version=version, **data)
        model = TarifFournisseurModel(**asdict(item))
        return self._append(model, supplier, "TARIF", item.id_tarif, acteur_id, asdict(item), commit=commit)

    def ajouter_regle_ug(self, organisation_id, fournisseur_id, offre_id, data, acteur_id):
        supplier, _ = self._obtenir_offre(organisation_id, fournisseur_id, offre_id)
        version = self.repo.prochaine_version(RegleUGFournisseurModel, RegleUGFournisseurModel.version, offre_id)
        item = RegleUGFournisseur(organisation_id=organisation_id, offre_id=offre_id, version=version, **data)
        model = RegleUGFournisseurModel(**asdict(item))
        return self._append(model, supplier, "REGLE_UG", item.id_regle_ug, acteur_id, asdict(item))

    def _obtenir_offre(self, organisation_id, fournisseur_id, offre_id):
        supplier = self.obtenir(organisation_id, fournisseur_id)
        offer = self.session.scalar(select(ProduitFournisseurModel).where(ProduitFournisseurModel.id_offre == offre_id, ProduitFournisseurModel.fournisseur_id == fournisseur_id, ProduitFournisseurModel.organisation_id == organisation_id))
        if offer is None:
            raise LookupError("Offre fournisseur introuvable.")
        return supplier, offer

    def _append(self, model, supplier, kind, object_id, actor_id, after, before=None, commit_model=True, *, commit=True):
        try:
            if commit_model:
                self.session.add(model)
            self.session.flush()
            self.repo.ajouter_evenement(supplier.id_fournisseur, supplier.organisation_id, kind, object_id, "CREATION" if before is None else "MODIFICATION", actor_id, self._json_value(before), self._json_value(after))
            if commit:
                self.session.commit()
                self.session.refresh(model)
            return model
        except IntegrityError as exc:
            self.session.rollback()
            if kind == "OFFRE":
                raise ValueError("Ce produit et conditionnement sont déjà associés à ce fournisseur.") from exc
            raise ValueError("Enregistrement refusé ; vérifiez les données et versions.") from exc

    @staticmethod
    def _snapshot(model):
        keys = ("code", "nom", "raison_sociale", "contact", "telephone", "email", "adresse", "actif", "revision")
        return {key: getattr(model, key) for key in keys}



    @staticmethod
    def _json_value(value):
        if isinstance(value, dict):
            return {key: FournisseursService._json_value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [FournisseursService._json_value(item) for item in value]
        if isinstance(value, (UUID, date)):
            return str(value)
        if isinstance(value, Decimal):
            return format(value, "f")
        return value
