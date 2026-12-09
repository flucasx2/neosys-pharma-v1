from neosys_pharma.domain.catalogue import NatureMedicament, PrincipeActif, ClasseTherapeutique, GroupeSubstitution, ModeDelivrance, CompositionProduit, ClassificationProduit, SubstitutionProduit
from neosys_pharma.domain.tarification import RegimeTVA
from dataclasses import asdict, fields
from typing import Protocol
from uuid import UUID
from neosys_pharma.domain.catalogue import (
    CategorieProduit, FormePharmaceutique, Laboratoire, Produit, Conditionnement,
    ReferenceProduit, verifier_hierarchie,
)


class CatalogueRepository(Protocol):
    def obtenir(self, classe, identifiant: UUID, organisation_id: UUID): ...
    def lister(self, classe, organisation_id: UUID, **filters): ...
    def rechercher_produits(self, organisation_id: UUID, recherche: str, page: int, taille: int): ...
    def enregistrer(self, entity): ...
    def transaction(self): ...
    def verrouiller_organisation(self, organisation_id: UUID): ...


class CatalogueService:
    def __init__(self, repository: CatalogueRepository):
        self.repo = repository

    def obtenir(self, classe, identifiant, org):
        item = self.repo.obtenir(classe, identifiant, org)
        if not item:
            raise LookupError("Objet du catalogue introuvable.")
        return item

    def valider(self, item):
        org = item.organisation_id
        if isinstance(item, CategorieProduit):
            verifier_hierarchie(item, lambda ident: self.repo.obtenir(CategorieProduit, ident, org))
        elif isinstance(item, Produit):
            for cls, ident in ((CategorieProduit, item.categorie_id), (FormePharmaceutique, item.forme_id), (Laboratoire, item.laboratoire_id), (NatureMedicament, item.nature_id), (ModeDelivrance, item.mode_delivrance_id)):
                if ident:
                    self.obtenir(cls, ident, org)
            if item.regime_tva_code and not self.repo.lister(RegimeTVA, org, code=item.regime_tva_code):
                raise LookupError("Régime TVA introuvable dans cette organisation.")
        elif isinstance(item, (CompositionProduit, ClassificationProduit, SubstitutionProduit)):
            self.obtenir(Produit, item.produit_id, org)
            cls, key = {CompositionProduit: (PrincipeActif, "principe_id"), ClassificationProduit: (ClasseTherapeutique, "classe_id"), SubstitutionProduit: (GroupeSubstitution, "groupe_id")}[type(item)]
            self.obtenir(cls, getattr(item, key), org)
        elif isinstance(item, Conditionnement):
            self.obtenir(Produit, item.produit_id, org)
        elif isinstance(item, ReferenceProduit):
            self.obtenir(Conditionnement, item.conditionnement_id, org)

    def enregistrer(self, item, *, nouveau=False, premier_conditionnement=None, acteur_id=None):
        # Category writes share an organization lock on PostgreSQL: two concurrent
        # reparentings cannot each validate an old tree and introduce a cycle.
        with self.repo.transaction():
            self.repo.verrouiller_organisation(item.organisation_id)
            self.valider(item)
            entity_id = getattr(item, next(field.name for field in fields(item) if field.name.startswith("id_")))
            ancien = self.repo.obtenir(type(item), entity_id, item.organisation_id)
            if ancien and isinstance(item, (Produit, Conditionnement)):
                item.etat_qualification = ancien.etat_qualification
                item.version_qualification = ancien.version_qualification
                item.empreinte_qualification = ancien.empreinte_qualification
                if isinstance(item, Produit):
                    item.decisions_qualification = dict(ancien.decisions_qualification or {})
                    sensitive = ("nom", "categorie_id", "forme_id", "laboratoire_id", "nature_id", "mode_delivrance_id",
                                 "regime_tva_code", "gestion_lot", "gestion_peremption", "fefo", "promotion_autorisee",
                                 "caracteristiques_techniques")
                    if any(getattr(ancien, name) != getattr(item, name) for name in sensitive):
                        item.decisions_qualification = {}
            if isinstance(item, Produit) and (nouveau or not self.repo.obtenir(Produit, item.id_produit, item.organisation_id)):
                if not isinstance(premier_conditionnement, Conditionnement) or premier_conditionnement.produit_id != item.id_produit or premier_conditionnement.organisation_id != item.organisation_id:
                    raise ValueError("Le premier conditionnement compatible est obligatoire.")
            self.repo.enregistrer(item)
            if premier_conditionnement:
                self.repo.enregistrer(premier_conditionnement)
            if acteur_id:
                self._invalider_apres_modification(item, ancien, acteur_id)
        return item

    def _invalider_apres_modification(self, item, ancien, acteur_id):
        from sqlalchemy import select
        from neosys_pharma.application.catalogue_qualification import CatalogueQualificationService
        from neosys_pharma.infrastructure.catalogue_models import (
            CategorieProduitModel, ConditionnementModel, CompositionProduitModel,
            FormePharmaceutiqueModel, LaboratoireModel, ModeDelivranceModel,
            NatureMedicamentModel, PrincipeActifModel, ProduitModel, ReferenceProduitModel,
        )
        from neosys_pharma.domain.catalogue import (
            CategorieProduit, CompositionProduit, Conditionnement, FormePharmaceutique,
            Laboratoire, ModeDelivrance, NatureMedicament, PrincipeActif, Produit, ReferenceProduit,
        )

        qualification = CatalogueQualificationService(self.repo.session)
        org = item.organisation_id
        reasons = []
        product_ids = set()
        pack_ids = set()
        if isinstance(item, Produit):
            sensible = ("nom", "categorie_id", "forme_id", "laboratoire_id", "nature_id", "mode_delivrance_id",
                        "regime_tva_code", "gestion_lot", "gestion_peremption", "fefo", "promotion_autorisee",
                        "caracteristiques_techniques")
            reasons = [f"Modification sensible du produit : {name}" for name in sensible
                       if ancien and getattr(ancien, name) != getattr(item, name)]
            if reasons:
                product_ids.add(item.id_produit)
        elif isinstance(item, Conditionnement):
            reasons = [f"Modification du conditionnement : {name}" for name in ("code", "libelle")
                       if ancien and getattr(ancien, name) != getattr(item, name)]
            if reasons:
                pack_ids.add(item.id_conditionnement)
        elif isinstance(item, ReferenceProduit):
            reasons = ["Ajout ou modification de référence commerciale du conditionnement."]
            pack = self.repo.obtenir(Conditionnement, item.conditionnement_id, org)
            if pack:
                pack_ids.add(pack.id_conditionnement)
        elif isinstance(item, CompositionProduit):
            reasons = ["Ajout ou modification de composition/dosage du produit."]
            product_ids.add(item.produit_id)
        elif isinstance(item, CategorieProduit):
            # Include descendant categories: a parent edit may change inherited
            # lot, expiry, FEFO or promotion rules for their products.
            category_ids = {item.id_categorie}
            frontier = {item.id_categorie}
            while frontier:
                children = set(self.repo.session.scalars(select(CategorieProduitModel.id_categorie).where(
                    CategorieProduitModel.organisation_id == org,
                    CategorieProduitModel.parent_id.in_(frontier),
                )).all())
                frontier = children - category_ids
                category_ids.update(frontier)
            products = self.repo.session.scalars(select(ProduitModel.id_produit).where(
                ProduitModel.organisation_id == org, ProduitModel.categorie_id.in_(category_ids),
            )).all()
            product_ids.update(products)
            reasons = ["Modification de catégorie principale ou de ses règles effectives."]
        else:
            key_by_type = {
                FormePharmaceutique: (ProduitModel.forme_id, "forme pharmaceutique"),
                Laboratoire: (ProduitModel.laboratoire_id, "laboratoire/fabricant"),
                NatureMedicament: (ProduitModel.nature_id, "nature"),
                ModeDelivrance: (ProduitModel.mode_delivrance_id, "conditions de délivrance"),
            }
            if type(item) in key_by_type:
                column, label = key_by_type[type(item)]
                product_ids.update(self.repo.session.scalars(select(ProduitModel.id_produit).where(
                    ProduitModel.organisation_id == org, column == getattr(item, next(field.name for field in fields(item) if field.name.startswith("id_"))),
                )).all())
                reasons = [f"Modification du référentiel {label}."]
            elif isinstance(item, PrincipeActif):
                product_ids.update(self.repo.session.scalars(select(CompositionProduitModel.produit_id).where(
                    CompositionProduitModel.organisation_id == org,
                    CompositionProduitModel.principe_id == item.id_principe,
                    CompositionProduitModel.actif.is_(True),
                )).all())
                reasons = ["Modification du référentiel de principe actif."]

        for product_id in product_ids:
            qualification.invalider_produit(product_id, org, acteur_id, reasons)
        for pack_id in pack_ids:
            qualification.invalider_conditionnement(pack_id, org, acteur_id, reasons)

    def detail_produit(self, identifiant, org):
        result = asdict(self.obtenir(Produit, identifiant, org))
        result['conditionnements'] = []
        for item in self.repo.lister(Conditionnement, org, produit_id=identifiant):
            row = asdict(item)
            row['references'] = [asdict(ref) for ref in self.repo.lister(ReferenceProduit, org, conditionnement_id=item.id_conditionnement)]
            result['conditionnements'].append(row)
        current = result['categorie_id']
        result['categories'] = []
        while current:
            category = self.obtenir(CategorieProduit, current, org)
            result['categories'].append(asdict(category))
            current = category.parent_id
        for key, cls in (("compositions", CompositionProduit), ("classifications", ClassificationProduit), ("substitutions", SubstitutionProduit)):
            result[key] = [asdict(x) for x in self.repo.lister(cls, org, produit_id=identifiant)]
        category = self.obtenir(CategorieProduit, result['categorie_id'], org)
        result['regles_effectives'] = {key: result[key] if result[key] is not None else getattr(category, key) for key in ('gestion_lot', 'gestion_peremption', 'fefo', 'promotion_autorisee')}
        return result
