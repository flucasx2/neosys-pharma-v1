"""Persistance P1 additive des devises, taux et snapshots immuables."""
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID
from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, Numeric, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from neosys_pharma.infrastructure.database import Base


class DeviseModel(Base):
    __tablename__ = "p1_devises"
    code: Mapped[str] = mapped_column(String(3), primary_key=True)
    code_numerique: Mapped[str] = mapped_column(String(3), unique=True)
    nom: Mapped[str] = mapped_column(String(80))
    unites_mineures: Mapped[int] = mapped_column()
    active: Mapped[bool] = mapped_column(default=True)


class OrganisationMonnaieModel(Base):
    __tablename__ = "p1_organisation_monnaie"
    __table_args__ = (
        ForeignKeyConstraint(["devise_reference"], ["p1_devises.code"], name="fk_p1_org_currency"),
        CheckConstraint("length(pays_iso) = 2 AND pays_iso = upper(pays_iso)", name="ck_p1_org_pays_iso"),
        CheckConstraint("validite_taux_indicatif_heures BETWEEN 1 AND 168", name="ck_p1_org_fx_validity_hours"),
    )
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), primary_key=True)
    pays_iso: Mapped[str] = mapped_column(String(2))
    devise_reference: Mapped[str] = mapped_column(String(3))
    validite_taux_indicatif_heures: Mapped[int] = mapped_column(Integer, default=72, server_default="72")
    verrouillee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    modifiee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TauxChangeModel(Base):
    __tablename__ = "p1_taux_change"
    __table_args__ = (
        ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p1_rate_org"),
        ForeignKeyConstraint(["devise_source"], ["p1_devises.code"], name="fk_p1_rate_source"),
        ForeignKeyConstraint(["devise_cible"], ["p1_devises.code"], name="fk_p1_rate_target"),
        ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p1_rate_author_org"),
        CheckConstraint("devise_source <> devise_cible", name="ck_p1_rate_pair"),
        CheckConstraint("taux > 0", name="ck_p1_rate_positive"),
        CheckConstraint("nature IN ('INDICATIF', 'BANCAIRE_REEL')", name="ck_p1_rate_nature"),
        CheckConstraint("valide_jusqua >= acquis_le", name="ck_p1_rate_validity"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p1_rate_idempotency"),
        Index("ix_p1_rate_org_pair_date", "organisation_id", "devise_source", "devise_cible", "date_valeur"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    devise_source: Mapped[str] = mapped_column(String(3), nullable=False)
    devise_cible: Mapped[str] = mapped_column(String(3), nullable=False)
    taux: Mapped[Decimal] = mapped_column(Numeric(20, 12), nullable=False)
    source: Mapped[str] = mapped_column(String(160), nullable=False)
    date_valeur: Mapped[date] = mapped_column(Date, nullable=False)
    acquis_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valide_jusqua: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    nature: Mapped[str] = mapped_column(String(20), nullable=False)
    auteur_id: Mapped[UUID | None] = mapped_column(Uuid)
    justification: Mapped[str | None] = mapped_column(String(1000))
    cle_idempotence: Mapped[UUID | None] = mapped_column(Uuid)
    empreinte: Mapped[str | None] = mapped_column(String(64))


class SnapshotConversionModel(Base):
    __tablename__ = "p1_snapshots_conversion"
    __table_args__ = (
        ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p1_snapshot_org"),
        ForeignKeyConstraint(["devise_source"], ["p1_devises.code"], name="fk_p1_snapshot_source"),
        ForeignKeyConstraint(["devise_cible"], ["p1_devises.code"], name="fk_p1_snapshot_target"),
        ForeignKeyConstraint(["taux_id"], ["p1_taux_change.id"], name="fk_p1_snapshot_rate"),
        ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p1_snapshot_author_org"),
        CheckConstraint("montant_original >= 0", name="ck_p1_snapshot_original_nonnegative"),
        CheckConstraint("montant_converti >= 0", name="ck_p1_snapshot_converted_nonnegative"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p1_snapshot_idempotency"),
        Index("ix_p1_snapshot_org_created", "organisation_id", "cree_le"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    auteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cle_idempotence: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    empreinte: Mapped[str] = mapped_column(String(64), nullable=False)
    devise_source: Mapped[str] = mapped_column(String(3), nullable=False)
    devise_cible: Mapped[str] = mapped_column(String(3), nullable=False)
    montant_original: Mapped[Decimal] = mapped_column(Numeric(30, 8), nullable=False)
    taux: Mapped[Decimal] = mapped_column(Numeric(20, 12), nullable=False)
    montant_converti: Mapped[Decimal] = mapped_column(Numeric(30, 8), nullable=False)
    residu_arrondi: Mapped[Decimal] = mapped_column(Numeric(30, 12), nullable=False)
    version_arrondi: Mapped[str] = mapped_column(String(32), nullable=False)
    taux_id: Mapped[UUID | None] = mapped_column(Uuid)
    nature: Mapped[str] = mapped_column(String(20), nullable=False)
    finalite: Mapped[str] = mapped_column(String(20), nullable=False)
    source_taux: Mapped[str] = mapped_column(String(160), nullable=False)
    date_valeur: Mapped[date] = mapped_column(Date, nullable=False)
    acquis_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
