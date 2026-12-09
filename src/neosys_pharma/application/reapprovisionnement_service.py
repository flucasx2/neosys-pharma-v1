"""Services de préparation de réapprovisionnement P6, sans création de commande."""
from datetime import date
from uuid import uuid4
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from neosys_pharma.domain.reapprovisionnement import ListeCommande, LigneListeCommande, ParametrageStockSite, quantite_suggeree
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel
from neosys_pharma.infrastructure.fournisseurs_models import FournisseurModel, ProduitFournisseurModel, RegleUGFournisseurModel, TarifFournisseurModel
from neosys_pharma.infrastructure.organisation_models import SiteModel
from neosys_pharma.infrastructure.reapprovisionnement_models import EvenementReapprovisionnementModel, LigneListeCommandeModel, ListeCommandeModel, ParametrageStockSiteModel
from neosys_pharma.infrastructure.stock_models import LotModel, StockEmplacementModel


class ReapprovisionnementService:
    def __init__(self, session):
        self.session = session

    def _site(self, organisation_id, site_id):
        site = self.session.scalar(select(SiteModel).where(SiteModel.id_site == site_id, SiteModel.organisation_id == organisation_id, SiteModel.actif.is_(True)))
        if site is None:
            raise LookupError("Site introuvable ou inactif dans cette organisation.")
        return site

    def _produit_conditionnement(self, organisation_id, produit_id, conditionnement_id):
        product = self.session.scalar(select(ProduitModel).where(ProduitModel.id_produit == produit_id, ProduitModel.organisation_id == organisation_id, ProduitModel.actif.is_(True)))
        pack = self.session.scalar(select(ConditionnementModel).where(ConditionnementModel.id_conditionnement == conditionnement_id, ConditionnementModel.produit_id == produit_id, ConditionnementModel.organisation_id == organisation_id, ConditionnementModel.actif.is_(True)))
        if product is None or pack is None:
            raise LookupError("Produit ou conditionnement introuvable dans cette organisation.")
        return product, pack

    @staticmethod
    def _snapshot(model):
        return {key: getattr(model, key) for key in ("id_parametrage", "produit_id", "conditionnement_id", "stock_minimum", "stock_cible", "quantite_habituelle", "actif", "date_prise_effet", "revision")}

    @staticmethod
    def _json(value):
        if isinstance(value, dict): return {key: ReapprovisionnementService._json(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)): return [ReapprovisionnementService._json(item) for item in value]
        if hasattr(value, "isoformat"): return value.isoformat()
        if hasattr(value, "hex"): return str(value)
        return value

    def _event(self, org, site, kind, object_id, action, actor, before, after):
        self.session.add(EvenementReapprovisionnementModel(organisation_id=org, site_id=site, type_objet=kind, id_objet=object_id, action=action, acteur_id=actor, avant=self._json(before), apres=self._json(after)))

    def parametres(self, org, site):
        self._site(org, site)
        rows = list(self.session.scalars(select(ParametrageStockSiteModel).where(ParametrageStockSiteModel.organisation_id == org, ParametrageStockSiteModel.site_id == site).order_by(ParametrageStockSiteModel.actif.desc(), ParametrageStockSiteModel.date_prise_effet.desc())))
        return [self._parametre_dict(row) for row in rows]

    def _parametre_dict(self, row):
        product, pack = self._produit_conditionnement(row.organisation_id, row.produit_id, row.conditionnement_id)
        return {"id_parametrage": row.id_parametrage, "site_id": row.site_id, "produit_id": row.produit_id, "conditionnement_id": row.conditionnement_id, "produit_nom": product.nom, "conditionnement_nom": pack.libelle, "code_conditionnement": pack.code, "stock_minimum": row.stock_minimum, "stock_cible": row.stock_cible, "quantite_habituelle": row.quantite_habituelle, "actif": row.actif, "date_prise_effet": row.date_prise_effet, "revision": row.revision}

    def enregistrer_parametre(self, org, site, data, actor):
        self._site(org, site)
        self._produit_conditionnement(org, data["produit_id"], data["conditionnement_id"])
        item = ParametrageStockSite(organisation_id=org, site_id=site, **data)
        row = self.session.scalar(select(ParametrageStockSiteModel).where(ParametrageStockSiteModel.organisation_id == org, ParametrageStockSiteModel.site_id == site, ParametrageStockSiteModel.conditionnement_id == item.conditionnement_id))
        before = self._snapshot(row) if row else None
        if row:
            for key in ("stock_minimum", "stock_cible", "quantite_habituelle", "actif", "date_prise_effet"):
                setattr(row, key, getattr(item, key))
            row.revision += 1
            row.modifie_par = actor
            action = "MODIFICATION"
        else:
            row = ParametrageStockSiteModel(organisation_id=org, site_id=site, produit_id=item.produit_id, conditionnement_id=item.conditionnement_id, stock_minimum=item.stock_minimum, stock_cible=item.stock_cible, quantite_habituelle=item.quantite_habituelle, actif=item.actif, date_prise_effet=item.date_prise_effet, cree_par=actor, modifie_par=actor)
            self.session.add(row)
            action = "CREATION"
        self.session.flush()
        self._event(org, site, "PARAMETRAGE_STOCK", row.id_parametrage, action, actor, before, self._snapshot(row))
        self.session.commit()
        self.session.refresh(row)
        return self._parametre_dict(row)

    def besoins(self, org, site):
        self._site(org, site)
        params = list(self.session.scalars(select(ParametrageStockSiteModel).where(ParametrageStockSiteModel.organisation_id == org, ParametrageStockSiteModel.site_id == site, ParametrageStockSiteModel.actif.is_(True), ParametrageStockSiteModel.date_prise_effet <= date.today()).order_by(ParametrageStockSiteModel.id_parametrage)))
        totals = {pack_id: (physical, reserved) for pack_id, physical, reserved in self.session.execute(select(LotModel.conditionnement_id, func.coalesce(func.sum(StockEmplacementModel.physique), 0), func.coalesce(func.sum(StockEmplacementModel.reserve), 0)).join(StockEmplacementModel, (StockEmplacementModel.lot_id == LotModel.id) & (StockEmplacementModel.organisation_id == LotModel.organisation_id)).where(StockEmplacementModel.organisation_id == org, StockEmplacementModel.site_id == site).group_by(LotModel.conditionnement_id))}
        result = []
        today = date.today()
        for row in params:
            product, pack = self._produit_conditionnement(org, row.produit_id, row.conditionnement_id)
            physical, reserved = totals.get(row.conditionnement_id, (0, 0))
            sellable = physical - reserved
            offers = self._offers(org, row.conditionnement_id, today)
            result.append({"id_parametrage": row.id_parametrage, "produit_id": row.produit_id, "conditionnement_id": row.conditionnement_id, "produit_nom": product.nom, "conditionnement_nom": pack.libelle, "code_conditionnement": pack.code, "stock_physique": physical, "stock_reserve": reserved, "stock_vendable": sellable, "stock_minimum": row.stock_minimum, "stock_cible": row.stock_cible, "quantite_habituelle": row.quantite_habituelle, "quantite_suggeree": quantite_suggeree(row.stock_cible, sellable), "offres": offers, "unites_gratuites_indicatives": any(offer["regle_ug"] for offer in offers)})
        return result

    def _offers(self, org, pack, on_date):
        offers = list(self.session.execute(select(ProduitFournisseurModel, FournisseurModel).join(FournisseurModel, (FournisseurModel.id_fournisseur == ProduitFournisseurModel.fournisseur_id) & (FournisseurModel.organisation_id == ProduitFournisseurModel.organisation_id)).where(ProduitFournisseurModel.organisation_id == org, ProduitFournisseurModel.conditionnement_id == pack, ProduitFournisseurModel.actif.is_(True), FournisseurModel.actif.is_(True), ProduitFournisseurModel.date_debut <= on_date, (ProduitFournisseurModel.date_fin.is_(None) | (ProduitFournisseurModel.date_fin >= on_date))).order_by(FournisseurModel.nom)))
        result = []
        for offer, supplier in offers:
            price = self.session.scalar(select(TarifFournisseurModel).where(TarifFournisseurModel.offre_id == offer.id_offre, TarifFournisseurModel.organisation_id == org, TarifFournisseurModel.date_debut <= on_date, (TarifFournisseurModel.date_fin.is_(None) | (TarifFournisseurModel.date_fin >= on_date))).order_by(TarifFournisseurModel.version.desc()))
            ug = self.session.scalar(select(RegleUGFournisseurModel).where(RegleUGFournisseurModel.offre_id == offer.id_offre, RegleUGFournisseurModel.organisation_id == org, RegleUGFournisseurModel.date_debut <= on_date, (RegleUGFournisseurModel.date_fin.is_(None) | (RegleUGFournisseurModel.date_fin >= on_date))).order_by(RegleUGFournisseurModel.version.desc()))
            result.append({"fournisseur_id": supplier.id_fournisseur, "fournisseur_nom": supplier.nom, "reference_fournisseur": offer.reference_fournisseur, "tarif": {"montant": price.montant, "devise": price.devise} if price else None, "regle_ug": {"quantite_achetee": ug.quantite_achetee, "quantite_gratuite": ug.quantite_gratuite} if ug else None})
        return result

    def creer_liste(self, org, site, nom, actor):
        self._site(org, site)
        item = ListeCommande(organisation_id=org, site_id=site, nom=nom)
        row = ListeCommandeModel(id_liste=item.id_liste, organisation_id=org, site_id=site, nom=item.nom, statut=item.statut, cree_par=actor)
        self.session.add(row)
        self.session.flush()
        self._event(org, site, "LISTE", row.id_liste, "CREATION", actor, None, {"nom": row.nom, "statut": row.statut})
        self.session.commit()
        return self.liste(org, site, row.id_liste)

    def lister_listes(self, org, site):
        self._site(org, site)
        rows = list(self.session.scalars(select(ListeCommandeModel).where(ListeCommandeModel.organisation_id == org, ListeCommandeModel.site_id == site).order_by(ListeCommandeModel.modifie_le.desc())))
        return [self.liste(org, site, row.id_liste) for row in rows]

    def liste(self, org, site, liste_id):
        row = self.session.scalar(select(ListeCommandeModel).where(ListeCommandeModel.id_liste == liste_id, ListeCommandeModel.organisation_id == org, ListeCommandeModel.site_id == site))
        if row is None:
            raise LookupError("Liste de commande introuvable dans ce site.")
        lines = list(self.session.scalars(select(LigneListeCommandeModel).where(LigneListeCommandeModel.liste_id == liste_id, LigneListeCommandeModel.organisation_id == org).order_by(LigneListeCommandeModel.cree_le)))
        return {"id_liste": row.id_liste, "site_id": row.site_id, "nom": row.nom, "statut": row.statut, "cree_le": row.cree_le, "modifie_le": row.modifie_le, "lignes": [{"id_ligne": line.id_ligne, "produit_id": line.produit_id, "conditionnement_id": line.conditionnement_id, "produit_nom": self._produit_conditionnement(org, line.produit_id, line.conditionnement_id)[0].nom, "conditionnement_nom": self._produit_conditionnement(org, line.produit_id, line.conditionnement_id)[1].libelle, "quantite": line.quantite} for line in lines]}

    def _get_list(self, org, site, liste_id):
        self._site(org, site)
        row = self.session.scalar(select(ListeCommandeModel).where(ListeCommandeModel.id_liste == liste_id, ListeCommandeModel.organisation_id == org, ListeCommandeModel.site_id == site))
        if row is None: raise LookupError("Liste de commande introuvable dans ce site.")
        return row

    def ajouter_ligne(self, org, site, liste_id, data, actor):
        row = self._get_list(org, site, liste_id)
        product, pack = self._produit_conditionnement(org, data["produit_id"], data["conditionnement_id"])
        item = LigneListeCommande(organisation_id=org, liste_id=liste_id, **data)
        line = LigneListeCommandeModel(id_ligne=item.id_ligne, organisation_id=org, liste_id=liste_id, produit_id=product.id_produit, conditionnement_id=pack.id_conditionnement, quantite=item.quantite)
        self.session.add(line)
        row.modifie_le = func.now()
        try:
            self.session.flush()
            self._event(org, site, "LIGNE", line.id_ligne, "AJOUT", actor, None, {"liste_id": liste_id, "produit_id": product.id_produit, "conditionnement_id": pack.id_conditionnement, "quantite": line.quantite})
            row.modifie_le = func.now()
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ValueError("Ce conditionnement existe déjà dans la liste.") from exc
        return self.liste(org, site, liste_id)

    def modifier_ligne(self, org, site, liste_id, line_id, quantite, actor):
        row = self._get_list(org, site, liste_id)
        line = self.session.scalar(select(LigneListeCommandeModel).where(LigneListeCommandeModel.id_ligne == line_id, LigneListeCommandeModel.liste_id == liste_id, LigneListeCommandeModel.organisation_id == org))
        if line is None: raise LookupError("Ligne de liste introuvable.")
        item = LigneListeCommande(organisation_id=org, liste_id=liste_id, produit_id=line.produit_id, conditionnement_id=line.conditionnement_id, quantite=quantite, id_ligne=line_id)
        before = {"quantite": line.quantite}
        line.quantite = item.quantite
        row.modifie_le = func.now()
        self._event(org, site, "LIGNE", line_id, "MODIFICATION", actor, before, {"quantite": line.quantite})
        self.session.commit()
        return self.liste(org, site, liste_id)

    def supprimer_ligne(self, org, site, liste_id, line_id, actor):
        self._get_list(org, site, liste_id)
        line = self.session.scalar(select(LigneListeCommandeModel).where(LigneListeCommandeModel.id_ligne == line_id, LigneListeCommandeModel.liste_id == liste_id, LigneListeCommandeModel.organisation_id == org))
        if line is None: raise LookupError("Ligne de liste introuvable.")
        before = {"produit_id": line.produit_id, "conditionnement_id": line.conditionnement_id, "quantite": line.quantite}
        self._event(org, site, "LIGNE", line_id, "SUPPRESSION", actor, before, {"liste_id": liste_id})
        self.session.delete(line)
        self.session.commit()
