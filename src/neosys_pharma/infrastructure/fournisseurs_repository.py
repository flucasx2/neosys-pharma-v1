from uuid import uuid4
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from neosys_pharma.infrastructure.fournisseurs_models import (
    ConditionsCommercialesFournisseurModel, EvenementFournisseurModel, FournisseurModel,
    ProduitFournisseurModel, RegleUGFournisseurModel, TarifFournisseurModel,
)


class SqlAlchemyFournisseursRepository:
    def __init__(self, session: Session):
        self.session = session

    def fournisseur(self, identifiant, organisation_id):
        return self.session.scalar(select(FournisseurModel).where(FournisseurModel.id_fournisseur == identifiant, FournisseurModel.organisation_id == organisation_id))

    def fournisseur_par_code(self, code, organisation_id):
        return self.session.scalar(select(FournisseurModel).where(FournisseurModel.code == code, FournisseurModel.organisation_id == organisation_id))

    def lister_fournisseurs(self, organisation_id, recherche=None, actif=None):
        query = select(FournisseurModel).where(FournisseurModel.organisation_id == organisation_id)
        if recherche:
            term = f"%{recherche.strip().casefold()}%"
            query = query.where(or_(func.lower(FournisseurModel.code).like(term), func.lower(FournisseurModel.nom).like(term), func.lower(FournisseurModel.raison_sociale).like(term)))
        if actif is not None:
            query = query.where(FournisseurModel.actif.is_(actif))
        return list(self.session.scalars(query.order_by(FournisseurModel.nom, FournisseurModel.code)))

    def conditions(self, fournisseur_id, organisation_id):
        return list(self.session.scalars(select(ConditionsCommercialesFournisseurModel).where(ConditionsCommercialesFournisseurModel.fournisseur_id == fournisseur_id, ConditionsCommercialesFournisseurModel.organisation_id == organisation_id).order_by(ConditionsCommercialesFournisseurModel.version.desc())))

    def offres(self, fournisseur_id, organisation_id, actives_seulement=False):
        query = select(ProduitFournisseurModel).where(ProduitFournisseurModel.fournisseur_id == fournisseur_id, ProduitFournisseurModel.organisation_id == organisation_id)
        if actives_seulement:
            query = query.where(ProduitFournisseurModel.actif.is_(True))
        return list(self.session.scalars(query.order_by(ProduitFournisseurModel.cree_le.desc())))

    def historique_tarifs(self, offre_id, organisation_id):
        return list(self.session.scalars(select(TarifFournisseurModel).where(TarifFournisseurModel.offre_id == offre_id, TarifFournisseurModel.organisation_id == organisation_id).order_by(TarifFournisseurModel.version.desc())))

    def historique_ug(self, offre_id, organisation_id):
        return list(self.session.scalars(select(RegleUGFournisseurModel).where(RegleUGFournisseurModel.offre_id == offre_id, RegleUGFournisseurModel.organisation_id == organisation_id).order_by(RegleUGFournisseurModel.version.desc())))

    def evenements(self, fournisseur_id, organisation_id):
        return list(self.session.scalars(select(EvenementFournisseurModel).where(EvenementFournisseurModel.fournisseur_id == fournisseur_id, EvenementFournisseurModel.organisation_id == organisation_id).order_by(EvenementFournisseurModel.cree_le.desc(), EvenementFournisseurModel.id_evenement)))

    def prochaine_version(self, model, champ, parent_id):
        return (self.session.scalar(select(func.max(champ)).select_from(model).where(getattr(model, "offre_id" if model in (TarifFournisseurModel, RegleUGFournisseurModel) else "fournisseur_id") == parent_id)) or 0) + 1

    def ajouter_evenement(self, fournisseur_id, organisation_id, type_objet, id_objet, action, acteur_id, avant, apres):
        self.session.add(EvenementFournisseurModel(id_evenement=uuid4(), fournisseur_id=fournisseur_id, organisation_id=organisation_id, type_objet=type_objet, id_objet=id_objet, action=action, acteur_id=acteur_id, avant=avant, apres=apres))
