"""Persisted, versioned P9 compositions and append-only activation journal."""
from uuid import UUID
from sqlalchemy import (
    CheckConstraint, Date, DateTime, DDL, ForeignKey, ForeignKeyConstraint,
    Index, Integer, JSON, String, UniqueConstraint, Uuid, event, text,
)
from sqlalchemy.orm import Mapped, mapped_column
from neosys_pharma.infrastructure.database import Base


class PackageCompositionModel(Base):
    __tablename__ = "p9_package_compositions"
    __table_args__ = (
        UniqueConstraint("id_composition", "organisation_id", name="uq_p9_package_composition_org"),
        UniqueConstraint("organisation_id", "produit_id", name="uq_p9_package_product"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p9_package_product_org"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_package_author_org"),
        CheckConstraint("version_courante >= 1", name="ck_p9_package_current_version"),
    )
    id_composition: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    produit_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    version_courante: Mapped[int] = mapped_column(Integer, nullable=False)
    version_active: Mapped[int | None] = mapped_column(Integer)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)


class PackageCompositionVersionModel(Base):
    __tablename__ = "p9_package_composition_versions"
    __table_args__ = (
        ForeignKeyConstraint(["composition_id", "organisation_id"], ["p9_package_compositions.id_composition", "p9_package_compositions.organisation_id"], name="fk_p9_package_version_parent_org"),
        ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_package_version_author_org"),
        UniqueConstraint("composition_id", "numero_version", name="uq_p9_package_version_number"),
        UniqueConstraint("id_version", "organisation_id", name="uq_p9_package_version_org"),
        UniqueConstraint("id_version", "composition_id", "organisation_id", name="uq_p9_package_version_composition_org"),
        CheckConstraint("numero_version >= 1", name="ck_p9_package_version_number"),
        CheckConstraint("fin IS NULL OR fin >= debut", name="ck_p9_package_version_period"),
        CheckConstraint("length(empreinte) = 64", name="ck_p9_package_version_hash"),
    )
    id_version: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    composition_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    numero_version: Mapped[int] = mapped_column(Integer, nullable=False)
    debut: Mapped[object] = mapped_column(Date, nullable=False)
    fin: Mapped[object | None] = mapped_column(Date)
    auteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    empreinte: Mapped[str] = mapped_column(String(64), nullable=False)
    instantane: Mapped[dict] = mapped_column(JSON, nullable=False)


class PackageCompositionLineModel(Base):
    __tablename__ = "p9_package_composition_lines"
    __table_args__ = (
        ForeignKeyConstraint(["version_id", "organisation_id"], ["p9_package_composition_versions.id_version", "p9_package_composition_versions.organisation_id"], name="fk_p9_package_line_version_org"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p9_package_line_product_org"),
        ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p9_package_line_pack_product_org"),
        UniqueConstraint("version_id", "produit_id", "conditionnement_id", name="uq_p9_package_line_component"),
        CheckConstraint("quantite > 0", name="ck_p9_package_line_quantity"),
    )
    id_ligne: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    produit_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    quantite: Mapped[int] = mapped_column(Integer, nullable=False)


class PackageCompositionActivationEventModel(Base):
    """Append-only actual activations and explicitly non-activation cutover markers."""
    __tablename__ = "p9_package_activation_events"
    __table_args__ = (
        ForeignKeyConstraint(["composition_id", "organisation_id"], ["p9_package_compositions.id_composition", "p9_package_compositions.organisation_id"], name="fk_p9_activation_composition_org"),
        ForeignKeyConstraint(["version_id", "composition_id", "organisation_id"], ["p9_package_composition_versions.id_version", "p9_package_composition_versions.composition_id", "p9_package_composition_versions.organisation_id"], name="fk_p9_activation_version_composition_org"),
        ForeignKeyConstraint(["version_remplacee_id", "composition_id", "organisation_id"], ["p9_package_composition_versions.id_version", "p9_package_composition_versions.composition_id", "p9_package_composition_versions.organisation_id"], name="fk_p9_activation_replaced_version_org"),
        ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_activation_author_org"),
        CheckConstraint("type_evenement IN ('ACTIVATION', 'BASELINE')", name="ck_p9_activation_event_type"),
        CheckConstraint("version_id IS NULL OR version_remplacee_id IS NULL OR version_id <> version_remplacee_id", name="ck_p9_activation_versions_differ"),
        CheckConstraint("(type_evenement = 'ACTIVATION' AND version_id IS NOT NULL AND auteur_id IS NOT NULL AND activee_le IS NOT NULL) OR (type_evenement = 'BASELINE' AND auteur_id IS NULL AND activee_le IS NULL AND version_remplacee_id IS NULL)", name="ck_p9_activation_event_payload"),
        UniqueConstraint("id_evenement", "organisation_id", name="uq_p9_activation_event_org"),
        Index("uq_p9_activation_once", "composition_id", "version_id", unique=True, sqlite_where=text("type_evenement = 'ACTIVATION'"), postgresql_where=text("type_evenement = 'ACTIVATION'")),
        Index("uq_p9_activation_baseline_once", "composition_id", unique=True, sqlite_where=text("type_evenement = 'BASELINE'"), postgresql_where=text("type_evenement = 'BASELINE'")),
    )
    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    composition_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    version_id: Mapped[UUID | None] = mapped_column(Uuid)
    version_remplacee_id: Mapped[UUID | None] = mapped_column(Uuid)
    auteur_id: Mapped[UUID | None] = mapped_column(Uuid)
    type_evenement: Mapped[str] = mapped_column(String(24), nullable=False)
    activee_le: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    enregistre_le: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)


event.listen(PackageCompositionActivationEventModel.__table__, "after_create", DDL(
    "CREATE TRIGGER p9_package_activation_event_update_immutable BEFORE UPDATE ON p9_package_activation_events "
    "BEGIN SELECT RAISE(ABORT, 'P9 activation journal is append-only'); END"
).execute_if(dialect="sqlite"))
event.listen(PackageCompositionActivationEventModel.__table__, "after_create", DDL(
    "CREATE TRIGGER p9_package_activation_event_delete_immutable BEFORE DELETE ON p9_package_activation_events "
    "BEGIN SELECT RAISE(ABORT, 'P9 activation journal is append-only'); END"
).execute_if(dialect="sqlite"))
