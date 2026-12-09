"""Persistance additive des règlements d'importation P8 et de leur traçabilité."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (BigInteger, CheckConstraint, Date, DateTime, ForeignKey,
                        ForeignKeyConstraint, Index, JSON, Numeric, String,
                        Text, UniqueConstraint, Uuid, func)
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class PaiementImportModel(Base):
    __tablename__ = "p8_paiements_import"
    __table_args__ = (
        UniqueConstraint("organisation_id", "reference", name="uq_p8_payment_org_reference"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_payment_idempotency"),
        UniqueConstraint("id_paiement", "organisation_id", "site_id", "dossier_id", "fournisseur_id", name="uq_p8_payment_scope"),
        ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"],
                             ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"],
                             name="fk_p8_payment_dossier_scope"),
        ForeignKeyConstraint(["fournisseur_id", "organisation_id"],
                             ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"],
                             name="fk_p8_payment_supplier_org"),
        ForeignKeyConstraint(["cree_par", "organisation_id"],
                             ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                             name="fk_p8_payment_creator_org"),
        ForeignKeyConstraint(["annule_par", "organisation_id"],
                             ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                             name="fk_p8_payment_canceller_org"),
        ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p8_payment_currency"),
        CheckConstraint("montant > 0", name="ck_p8_payment_positive_amount"),
        CheckConstraint("length(trim(reference)) > 0 AND length(trim(moyen_paiement)) > 0", name="ck_p8_payment_required_text"),
        CheckConstraint("length(devise) = 3 AND devise = upper(devise)", name="ck_p8_payment_currency_format"),
        CheckConstraint("statut IN ('ENREGISTRE','ANNULE')", name="ck_p8_payment_status"),
        CheckConstraint("(statut = 'ENREGISTRE' AND annule_par IS NULL AND annule_le IS NULL AND motif_annulation IS NULL) OR (statut = 'ANNULE' AND annule_par IS NOT NULL AND annule_le IS NOT NULL AND length(trim(motif_annulation)) > 0)", name="ck_p8_payment_cancellation"),
        CheckConstraint("revision > 0", name="ck_p8_payment_revision"),
        Index("ix_p8_payment_org_site_dossier_date", "organisation_id", "site_id", "dossier_id", "date_paiement"),
        Index("ix_p8_payment_supplier_currency", "organisation_id", "fournisseur_id", "devise", "date_paiement"),
    )
    id_paiement: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    reference: Mapped[str] = mapped_column(String(120), nullable=False)
    date_paiement: Mapped[object] = mapped_column(Date, nullable=False)
    montant: Mapped[object] = mapped_column(Numeric(20, 4), nullable=False)
    devise: Mapped[str] = mapped_column(String(3), nullable=False)
    moyen_paiement: Mapped[str] = mapped_column(String(40), nullable=False)
    observations: Mapped[str | None] = mapped_column(String(2000))
    statut: Mapped[str] = mapped_column(String(16), nullable=False, default="ENREGISTRE", server_default="ENREGISTRE")
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
    annule_par: Mapped[UUID | None] = mapped_column(Uuid)
    annule_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motif_annulation: Mapped[str | None] = mapped_column(String(2000))


class AffectationPaiementImportModel(Base):
    __tablename__ = "p8_affectations_paiement_import"
    __table_args__ = (
        UniqueConstraint("id_affectation", "organisation_id", "site_id", "dossier_id", "fournisseur_id", name="uq_p8_payment_allocation_scope"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_payment_allocation_idempotency"),
        ForeignKeyConstraint(["paiement_id", "organisation_id", "site_id", "dossier_id", "fournisseur_id"],
                             ["p8_paiements_import.id_paiement", "p8_paiements_import.organisation_id", "p8_paiements_import.site_id", "p8_paiements_import.dossier_id", "p8_paiements_import.fournisseur_id"],
                             name="fk_p8_payment_allocation_payment_scope"),
        ForeignKeyConstraint(["version_proforma_id"], ["l10_versions_proforma_fournisseur.id_version"],
                             name="fk_p8_payment_allocation_proforma"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_allocation_creator_org"),
        ForeignKeyConstraint(["annule_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_allocation_canceller_org"),
        CheckConstraint("montant > 0", name="ck_p8_payment_allocation_positive"),
        CheckConstraint("statut IN ('ACTIVE','ANNULEE')", name="ck_p8_payment_allocation_status"),
        CheckConstraint("(statut = 'ACTIVE' AND annule_par IS NULL AND annule_le IS NULL AND motif_annulation IS NULL) OR (statut = 'ANNULEE' AND annule_par IS NOT NULL AND annule_le IS NOT NULL AND length(trim(motif_annulation)) > 0)", name="ck_p8_payment_allocation_cancel"),
        Index("ix_p8_payment_allocation_doc", "organisation_id", "version_proforma_id", "statut"),
        Index("ix_p8_payment_allocation_payment", "organisation_id", "paiement_id", "statut"),
    )
    id_affectation: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    paiement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    version_proforma_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    montant: Mapped[object] = mapped_column(Numeric(20, 4), nullable=False)
    statut: Mapped[str] = mapped_column(String(12), nullable=False, default="ACTIVE", server_default="ACTIVE")
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
    annule_par: Mapped[UUID | None] = mapped_column(Uuid)
    annule_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motif_annulation: Mapped[str | None] = mapped_column(String(2000))


class ConversionPaiementImportModel(Base):
    __tablename__ = "p8_conversions_paiement_import"
    __table_args__ = (
        UniqueConstraint("snapshot_conversion_id", name="uq_p8_payment_conversion_once"),
        ForeignKeyConstraint(["paiement_id", "organisation_id", "site_id", "dossier_id", "fournisseur_id"],
                             ["p8_paiements_import.id_paiement", "p8_paiements_import.organisation_id", "p8_paiements_import.site_id", "p8_paiements_import.dossier_id", "p8_paiements_import.fournisseur_id"],
                             name="fk_p8_payment_conversion_payment_scope"),
        ForeignKeyConstraint(["snapshot_conversion_id"], ["p1_snapshots_conversion.id"], name="fk_p8_payment_p1_snapshot"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_conversion_actor_org"),
        Index("ix_p8_payment_conversion_scope", "organisation_id", "site_id", "dossier_id", "paiement_id"),
    )
    id_conversion: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    paiement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    snapshot_conversion_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class JustificatifPaiementImportModel(Base):
    __tablename__ = "p8_justificatifs_paiement_import"
    __table_args__ = (
        UniqueConstraint("paiement_id", "sha256", name="uq_p8_payment_evidence_hash"),
        ForeignKeyConstraint(["paiement_id", "organisation_id", "site_id", "dossier_id", "fournisseur_id"],
                             ["p8_paiements_import.id_paiement", "p8_paiements_import.organisation_id", "p8_paiements_import.site_id", "p8_paiements_import.dossier_id", "p8_paiements_import.fournisseur_id"],
                             name="fk_p8_payment_evidence_payment_scope"),
        ForeignKeyConstraint(["depose_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_evidence_actor_org"),
        CheckConstraint("length(sha256) = 64", name="ck_p8_payment_evidence_sha"),
        CheckConstraint("taille_octets > 0 AND taille_octets <= 20971520", name="ck_p8_payment_evidence_size"),
        CheckConstraint("media_type IN ('application/pdf','image/jpeg','image/png')", name="ck_p8_payment_evidence_media"),
        CheckConstraint("length(trim(cle_stockage_prive)) > 0", name="ck_p8_payment_evidence_storage_key"),
        Index("ix_p8_payment_evidence_scope", "organisation_id", "site_id", "dossier_id", "paiement_id"),
    )
    id_justificatif: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    paiement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    media_type: Mapped[str] = mapped_column(String(80), nullable=False)
    taille_octets: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cle_stockage_prive: Mapped[str] = mapped_column(String(500), nullable=False)
    depose_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    depose_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class EvenementPaiementImportModel(Base):
    __tablename__ = "p8_evenements_paiement_import"
    __table_args__ = (
        UniqueConstraint("organisation_id", "operation", "cle_idempotence", name="uq_p8_payment_event_idempotency"),
        ForeignKeyConstraint(["paiement_id", "organisation_id", "site_id", "dossier_id", "fournisseur_id"],
                             ["p8_paiements_import.id_paiement", "p8_paiements_import.organisation_id", "p8_paiements_import.site_id", "p8_paiements_import.dossier_id", "p8_paiements_import.fournisseur_id"],
                             name="fk_p8_payment_event_scope"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_event_actor_org"),
        CheckConstraint("length(trim(operation)) > 0 AND length(trim(cle_idempotence)) > 0", name="ck_p8_payment_event_key"),
        Index("ix_p8_payment_event_scope_date", "organisation_id", "site_id", "dossier_id", "paiement_id", "cree_le"),
    )
    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    paiement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    operation: Mapped[str] = mapped_column(String(48), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    avant: Mapped[dict | None] = mapped_column(JSON)
    apres: Mapped[dict] = mapped_column(JSON, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
