from datetime import datetime, timezone
from uuid import UUID
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column
from neosys_pharma.infrastructure.database import Base


class FournisseurModel(Base):
    __tablename__ = "fournisseurs"
    __table_args__ = (UniqueConstraint("organisation_id", "code", name="uq_fournisseur_organisation_code"), UniqueConstraint("id_fournisseur", "organisation_id", name="uq_fournisseur_parent"))
    id_fournisseur: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    code: Mapped[str] = mapped_column(String(80))
    nom: Mapped[str] = mapped_column(String(200), index=True)
    raison_sociale: Mapped[str | None] = mapped_column(String(200))
    contact: Mapped[str | None] = mapped_column(String(200))
    telephone: Mapped[str | None] = mapped_column(String(80))
    email: Mapped[str | None] = mapped_column(String(254))
    adresse: Mapped[str | None] = mapped_column(String(1000))
    actif: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ConditionsCommercialesFournisseurModel(Base):
    __tablename__ = "conditions_commerciales_fournisseur"
    __table_args__ = (
        UniqueConstraint("fournisseur_id", "version", name="uq_conditions_fournisseur_version"),
        UniqueConstraint("id_conditions", "fournisseur_id", "organisation_id", name="uq_conditions_parent"),
        ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_conditions_fournisseur_org"),
        CheckConstraint("version > 0", name="ck_conditions_version_positive"),
        CheckConstraint("date_fin IS NULL OR date_fin >= date_debut", name="ck_conditions_dates"),
    )
    id_conditions: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    version: Mapped[int] = mapped_column(Integer)
    date_debut: Mapped[object] = mapped_column(Date)
    date_fin: Mapped[object | None] = mapped_column(Date)
    conditions: Mapped[str] = mapped_column(Text)
    reference_document: Mapped[str | None] = mapped_column(String(200))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now())


class ProduitFournisseurModel(Base):
    __tablename__ = "produits_fournisseurs"
    __table_args__ = (
        UniqueConstraint("fournisseur_id", "conditionnement_id", name="uq_offre_fournisseur_conditionnement"),
        UniqueConstraint("id_offre", "organisation_id", name="uq_offre_parent"),
        ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_offre_fournisseur_org"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_offre_produit_org"),
        ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_offre_conditionnement_produit_org"),
        CheckConstraint("date_fin IS NULL OR date_fin >= date_debut", name="ck_offre_dates"),
        Index("ix_offres_org_produit", "organisation_id", "produit_id"),
    )
    id_offre: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    produit_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    reference_fournisseur: Mapped[str | None] = mapped_column(String(200))
    cip_fournisseur: Mapped[str | None] = mapped_column(String(100))
    designation_fournisseur: Mapped[str | None] = mapped_column(String(300))
    conditionnement_fournisseur: Mapped[str | None] = mapped_column(String(200))
    date_debut: Mapped[object] = mapped_column(Date)
    date_fin: Mapped[object | None] = mapped_column(Date)
    actif: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


# A supplier reference is unique within its supplier and organisation, regardless
# of letter case or surrounding whitespace. Blank references remain optional.
Index(
    "uq_offre_fournisseur_reference_normalisee",
    ProduitFournisseurModel.organisation_id,
    ProduitFournisseurModel.fournisseur_id,
    func.lower(func.trim(ProduitFournisseurModel.reference_fournisseur)),
    unique=True,
    postgresql_where=(ProduitFournisseurModel.reference_fournisseur.is_not(None)
                      & (func.trim(ProduitFournisseurModel.reference_fournisseur) != "")),
    sqlite_where=(ProduitFournisseurModel.reference_fournisseur.is_not(None)
                  & (func.trim(ProduitFournisseurModel.reference_fournisseur) != "")),
)


class TarifFournisseurModel(Base):
    __tablename__ = "tarifs_fournisseur"
    __table_args__ = (
        UniqueConstraint("offre_id", "version", name="uq_tarif_offre_version"),
        ForeignKeyConstraint(["offre_id", "organisation_id"], ["produits_fournisseurs.id_offre", "produits_fournisseurs.organisation_id"], name="fk_tarif_offre_org"),
        CheckConstraint("version > 0 AND montant >= 0", name="ck_tarif_valeurs"),
        CheckConstraint("date_fin IS NULL OR date_fin >= date_debut", name="ck_tarif_dates"),
        CheckConstraint("length(devise) = 3", name="ck_tarif_devise"),
    )
    id_tarif: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    offre_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    version: Mapped[int] = mapped_column(Integer)
    date_debut: Mapped[object] = mapped_column(Date)
    date_fin: Mapped[object | None] = mapped_column(Date)
    montant: Mapped[object] = mapped_column(Numeric(14, 2))
    devise: Mapped[str] = mapped_column(String(3))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now())


class RegleUGFournisseurModel(Base):
    __tablename__ = "regles_ug_fournisseur"
    __table_args__ = (
        UniqueConstraint("offre_id", "version", name="uq_ug_offre_version"),
        ForeignKeyConstraint(["offre_id", "organisation_id"], ["produits_fournisseurs.id_offre", "produits_fournisseurs.organisation_id"], name="fk_ug_offre_org"),
        CheckConstraint("version > 0 AND quantite_achetee > 0 AND quantite_gratuite > 0", name="ck_ug_quantites"),
        CheckConstraint("date_fin IS NULL OR date_fin >= date_debut", name="ck_ug_dates"),
    )
    id_regle_ug: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    offre_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    version: Mapped[int] = mapped_column(Integer)
    date_debut: Mapped[object] = mapped_column(Date)
    date_fin: Mapped[object | None] = mapped_column(Date)
    quantite_achetee: Mapped[int] = mapped_column(Integer)
    quantite_gratuite: Mapped[int] = mapped_column(Integer)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now())


class EvenementFournisseurModel(Base):
    __tablename__ = "evenements_fournisseur"
    __table_args__ = (ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_evenement_fournisseur_org"), Index("ix_evenement_fournisseur_date", "fournisseur_id", "cree_le"))
    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    type_objet: Mapped[str] = mapped_column(String(40))
    id_objet: Mapped[UUID] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(String(40))
    acteur_id: Mapped[UUID | None] = mapped_column(Uuid)
    avant: Mapped[dict | None] = mapped_column(JSON)
    apres: Mapped[dict] = mapped_column(JSON)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now())
