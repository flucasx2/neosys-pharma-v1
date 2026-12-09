"""Persistance P6-02; les événements conservent les états antérieurs."""
from datetime import datetime, timezone
from uuid import UUID, uuid4
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, String, UniqueConstraint, Uuid, func, true
from sqlalchemy.orm import Mapped, mapped_column
from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class ParametrageStockSiteModel(Base):
    __tablename__ = "p6_parametrages_stock_site"
    __table_args__ = (
        UniqueConstraint("site_id", "conditionnement_id", name="uq_p6_param_site_conditionnement"),
        UniqueConstraint("id_parametrage", "organisation_id", name="uq_p6_param_org"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p6_param_site_org"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p6_param_produit_org"),
        ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p6_param_pack_org"),
        CheckConstraint("stock_minimum >= 0 AND stock_cible >= stock_minimum", name="ck_p6_param_seuils"),
        CheckConstraint("quantite_habituelle IS NULL OR quantite_habituelle >= 0", name="ck_p6_param_quantite_habituelle"),
        Index("ix_p6_param_org_site", "organisation_id", "site_id", "actif"),
    )
    id_parametrage: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    site_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    produit_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    stock_minimum: Mapped[int] = mapped_column(Integer)
    stock_cible: Mapped[int] = mapped_column(Integer)
    quantite_habituelle: Mapped[int | None] = mapped_column(Integer)
    actif: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    date_prise_effet: Mapped[object] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    cree_par: Mapped[UUID] = mapped_column(ForeignKey("utilisateurs.id_utilisateur"))
    modifie_par: Mapped[UUID] = mapped_column(ForeignKey("utilisateurs.id_utilisateur"))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now, server_default=func.now())


class ListeCommandeModel(Base):
    __tablename__ = "p6_listes_commande"
    __table_args__ = (
        UniqueConstraint("id_liste", "organisation_id", name="uq_p6_liste_org"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p6_liste_site_org"),
        CheckConstraint("statut = 'EN_PREPARATION'", name="ck_p6_liste_statut"),
        Index("ix_p6_liste_org_site_date", "organisation_id", "site_id", "cree_le"),
    )
    id_liste: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    site_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    nom: Mapped[str] = mapped_column(String(200))
    statut: Mapped[str] = mapped_column(String(30), nullable=False, default="EN_PREPARATION", server_default="EN_PREPARATION")
    cree_par: Mapped[UUID] = mapped_column(ForeignKey("utilisateurs.id_utilisateur"))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now, server_default=func.now())


class LigneListeCommandeModel(Base):
    __tablename__ = "p6_lignes_liste_commande"
    __table_args__ = (
        UniqueConstraint("liste_id", "conditionnement_id", name="uq_p6_ligne_liste_conditionnement"),
        ForeignKeyConstraint(["liste_id", "organisation_id"], ["p6_listes_commande.id_liste", "p6_listes_commande.organisation_id"], name="fk_p6_ligne_liste_org"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p6_ligne_produit_org"),
        ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p6_ligne_pack_org"),
        CheckConstraint("quantite > 0", name="ck_p6_ligne_quantite"),
    )
    id_ligne: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    liste_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    produit_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    quantite: Mapped[int] = mapped_column(Integer)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now, server_default=func.now())


class EvenementReapprovisionnementModel(Base):
    __tablename__ = "p6_evenements_reapprovisionnement"
    __table_args__ = (
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p6_event_site_org"),
        Index("ix_p6_event_org_site_date", "organisation_id", "site_id", "cree_le"),
    )
    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    site_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    type_objet: Mapped[str] = mapped_column(String(40))
    id_objet: Mapped[UUID] = mapped_column(Uuid, index=True)
    action: Mapped[str] = mapped_column(String(40))
    acteur_id: Mapped[UUID] = mapped_column(ForeignKey("utilisateurs.id_utilisateur"))
    avant: Mapped[dict | None] = mapped_column(JSON)
    apres: Mapped[dict] = mapped_column(JSON)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=func.now())
