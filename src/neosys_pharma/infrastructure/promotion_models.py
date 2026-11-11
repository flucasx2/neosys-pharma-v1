"""Persistance des configurations et versions immuables P9."""
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, Numeric, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from neosys_pharma.infrastructure.database import Base


class PromotionModel(Base):
    __tablename__ = "p9_promotions"
    __table_args__ = (
        UniqueConstraint("organisation_id", "code", name="uq_p9_promotion_org_code"),
        UniqueConstraint("id_promotion", "organisation_id", name="uq_p9_promotion_org"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_promotion_creator_org"),
        ForeignKeyConstraint(["modifie_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_promotion_editor_org"),
        CheckConstraint("taux > 0 AND taux <= 100", name="ck_p9_promotion_rate"),
        CheckConstraint("fin IS NULL OR fin >= debut", name="ck_p9_promotion_period"),
        CheckConstraint("version >= 1", name="ck_p9_promotion_version"),
    )
    id_promotion: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    code: Mapped[str] = mapped_column(String(80))
    nom: Mapped[str] = mapped_column(String(200))
    type_avantage: Mapped[str] = mapped_column(String(24), default="POURCENTAGE")
    taux: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    debut: Mapped[date] = mapped_column(Date)
    fin: Mapped[date | None] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    description: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    cree_par: Mapped[UUID] = mapped_column(Uuid)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    modifie_par: Mapped[UUID] = mapped_column(Uuid)
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PromotionSiteModel(Base):
    __tablename__ = "p9_promotion_sites"
    __table_args__ = (
        UniqueConstraint("promotion_id", "site_id", name="uq_p9_promotion_site"),
        ForeignKeyConstraint(["promotion_id", "organisation_id"], ["p9_promotions.id_promotion", "p9_promotions.organisation_id"], name="fk_p9_site_promotion_org"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p9_site_site_org"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    promotion_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    site_id: Mapped[UUID] = mapped_column(Uuid, index=True)


class PromotionLineModel(Base):
    __tablename__ = "p9_promotion_lines"
    __table_args__ = (
        UniqueConstraint("id", "organisation_id", name="uq_p9_line_org"),
        ForeignKeyConstraint(["promotion_id", "organisation_id"], ["p9_promotions.id_promotion", "p9_promotions.organisation_id"], name="fk_p9_line_promotion_org"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p9_line_product_org"),
        ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p9_line_pack_product_org"),
        UniqueConstraint("promotion_id", "produit_id", "conditionnement_id", name="uq_p9_line_target"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    promotion_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    produit_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    conditionnement_id: Mapped[UUID | None] = mapped_column(Uuid, index=True)


class PromotionVersionModel(Base):
    __tablename__ = "p9_promotion_versions"
    __table_args__ = (
        Index("uq_p9_promotion_version_id_org", "id", "organisation_id", unique=True),
        UniqueConstraint("promotion_id", "version", name="uq_p9_promotion_version"),
        ForeignKeyConstraint(["promotion_id", "organisation_id"], ["p9_promotions.id_promotion", "p9_promotions.organisation_id"], name="fk_p9_version_promotion_org"),
        ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_version_author_org"),
        CheckConstraint("version >= 1", name="ck_p9_version_positive"),
        CheckConstraint("length(snapshot_hash) = 64", name="ck_p9_version_hash"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    promotion_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON)
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    auteur_id: Mapped[UUID] = mapped_column(Uuid)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PromotionPolicyVersionModel(Base):
    """Append-only organization-wide ceiling revisions. No default policy exists."""
    __tablename__ = "p9_promotion_policy_versions"
    __table_args__ = (
        UniqueConstraint("organisation_id", "revision", name="uq_p9_policy_org_revision"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p9_policy_idempotency"),
        ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_policy_author_org"),
        CheckConstraint("revision >= 1", name="ck_p9_policy_revision_positive"),
        CheckConstraint("plafond_taux >= 0 AND plafond_taux <= 100", name="ck_p9_policy_ceiling_range"),
        CheckConstraint("length(empreinte) = 64", name="ck_p9_policy_hash_length"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    plafond_taux: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    auteur_id: Mapped[UUID] = mapped_column(Uuid)
    effective_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cle_idempotence: Mapped[UUID] = mapped_column(Uuid)
    empreinte: Mapped[str] = mapped_column(String(64))


class PromotionEventModel(Base):
    """Immutable promotion lifecycle and editorial audit events."""
    __tablename__ = "p9_promotion_events"
    __table_args__ = (
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p9_promotion_event_idempotency"),
        ForeignKeyConstraint(["promotion_id", "organisation_id"], ["p9_promotions.id_promotion", "p9_promotions.organisation_id"], name="fk_p9_event_promotion_org"),
        ForeignKeyConstraint(["version_id", "organisation_id"], ["p9_promotion_versions.id", "p9_promotion_versions.organisation_id"], name="fk_p9_event_version_org"),
        ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_event_author_org"),
        CheckConstraint("type_evenement IN ('BROUILLON', 'IMPORT_BROUILLON', 'BASELINE', 'VALIDEE', 'ACTIVEE', 'ANNULEE', 'ARRETEE', 'REPRISE', 'CHANGEMENT_EDITORIAL')", name="ck_p9_event_type"),
        CheckConstraint("length(empreinte) = 64", name="ck_p9_event_hash_length"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    promotion_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    version_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    type_evenement: Mapped[str] = mapped_column(String(32))
    effective_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    enregistre_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    auteur_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    motif: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    donnees: Mapped[dict] = mapped_column(JSON)
    cle_idempotence: Mapped[UUID] = mapped_column(Uuid)
    empreinte: Mapped[str] = mapped_column(String(64))


class ImportPromotionModel(Base):
    """Provenance et bilan d'un lot confirmé; les prévisualisations restent sans écriture."""
    __tablename__ = "p9_import_promotions"
    __table_args__ = (
        UniqueConstraint("id_import", "organisation_id", name="uq_p9_import_promotion_org"),
        UniqueConstraint("organisation_id", "empreinte_fichier", name="uq_p9_import_promotion_file"),
        ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_import_author_org"),
        CheckConstraint("format IN ('CSV', 'XLSX')", name="ck_p9_import_format"),
        CheckConstraint("length(empreinte_fichier) = 64", name="ck_p9_import_hash"),
    )
    id_import: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    nom_fichier: Mapped[str] = mapped_column(String(200))
    format: Mapped[str] = mapped_column(String(4))
    empreinte_fichier: Mapped[str] = mapped_column(String(64))
    auteur_id: Mapped[UUID] = mapped_column(Uuid)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    total_lignes: Mapped[int] = mapped_column(Integer)
    compteurs: Mapped[dict] = mapped_column(JSON)
    sites_ids: Mapped[list] = mapped_column(JSON)


class ImportPromotionLineModel(Base):
    __tablename__ = "p9_import_promotion_lines"
    __table_args__ = (
        UniqueConstraint("import_id", "numero_ligne", name="uq_p9_import_line_number"),
        ForeignKeyConstraint(["import_id", "organisation_id"], ["p9_import_promotions.id_import", "p9_import_promotions.organisation_id"], name="fk_p9_import_line_parent_org"),
        ForeignKeyConstraint(["promotion_id", "organisation_id"], ["p9_promotions.id_promotion", "p9_promotions.organisation_id"], name="fk_p9_import_line_promotion_org"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p9_import_line_product_org"),
        ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p9_import_line_pack_product_org"),
    )
    id_ligne: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    import_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    numero_ligne: Mapped[int] = mapped_column(Integer)
    promotion_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    produit_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    donnees_source: Mapped[dict] = mapped_column(JSON)
    statut: Mapped[str] = mapped_column(String(16))
    motifs: Mapped[list] = mapped_column(JSON)
