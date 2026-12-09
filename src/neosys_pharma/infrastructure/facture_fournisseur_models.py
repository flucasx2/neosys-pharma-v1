"""Factures définitives P7, versionnées et distinctes des proformas L10."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (BigInteger, CheckConstraint, Date, DateTime, ForeignKey,
    ForeignKeyConstraint, Index, Integer, JSON, Numeric, String, Text,
    UniqueConstraint, Uuid, func)
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class FactureFournisseurModel(Base):
    __tablename__ = "p7_factures_fournisseur"
    __table_args__ = (
        UniqueConstraint("organisation_id", "fournisseur_id", "reference_fournisseur", name="uq_p7_invoice_supplier_reference"),
        UniqueConstraint("id_facture", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_invoice_scope"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p7_invoice_site_org"),
        ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_p7_invoice_supplier_org"),
        ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"], ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"], name="fk_p7_invoice_dossier_scope"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_invoice_creator_org"),
        Index("ix_p7_invoice_org_site_date", "organisation_id", "site_id", "date_facture"),
        Index("ix_p7_invoice_dossier", "organisation_id", "dossier_id"),
        Index("ix_p7_invoice_supplier", "organisation_id", "fournisseur_id"),
    )
    id_facture: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation", name="fk_p7_factures_fournisseur_org"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID | None] = mapped_column(Uuid)
    reference_fournisseur: Mapped[str] = mapped_column(String(120), nullable=False)
    date_facture: Mapped[object] = mapped_column(Date, nullable=False)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class VersionFactureFournisseurModel(Base):
    __tablename__ = "p7_versions_facture_fournisseur"
    __table_args__ = (
        UniqueConstraint("facture_id", "revision", name="uq_p7_invoice_version"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_invoice_version_idempotency"),
        UniqueConstraint("id_version", "facture_id", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_invoice_version_scope"),
        ForeignKeyConstraint(["facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_factures_fournisseur.id_facture", "p7_factures_fournisseur.organisation_id", "p7_factures_fournisseur.site_id", "p7_factures_fournisseur.fournisseur_id"], name="fk_p7_invoice_version_root_scope"),
        ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p7_invoice_currency"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_invoice_version_creator_org"),
        CheckConstraint("revision > 0", name="ck_p7_invoice_revision"),
        CheckConstraint("statut IN ('ENREGISTREE','RAPPROCHEE','CONTESTEE','ANNULEE')", name="ck_p7_invoice_status"),
        CheckConstraint("base_fiscale IN ('HT','TTC','NON_PRECISEE')", name="ck_p7_invoice_tax_basis"),
        CheckConstraint("(montant_ht IS NULL OR montant_ht >= 0) AND (montant_taxes IS NULL OR montant_taxes >= 0) AND (montant_ttc IS NULL OR montant_ttc >= 0)", name="ck_p7_invoice_amounts_nonnegative"),
        CheckConstraint("montant_ht IS NOT NULL OR montant_taxes IS NOT NULL OR montant_ttc IS NOT NULL", name="ck_p7_invoice_amount_present"),
        CheckConstraint("length(devise) = 3 AND devise = upper(devise)", name="ck_p7_invoice_currency_format"),
        Index("ix_p7_invoice_version_status", "organisation_id", "site_id", "statut"),
    )
    id_version: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    facture_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    date_facture: Mapped[object] = mapped_column(Date, nullable=False)
    devise: Mapped[str] = mapped_column(String(3), nullable=False)
    montant_ht: Mapped[object | None] = mapped_column(Numeric(20, 4))
    montant_taxes: Mapped[object | None] = mapped_column(Numeric(20, 4))
    montant_ttc: Mapped[object | None] = mapped_column(Numeric(20, 4))
    base_fiscale: Mapped[str] = mapped_column(String(16), nullable=False)
    conditions_fiscales: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    statut: Mapped[str] = mapped_column(String(16), nullable=False, default="ENREGISTREE", server_default="ENREGISTREE")
    motif_correction: Mapped[str | None] = mapped_column(Text)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class LigneFactureFournisseurModel(Base):
    __tablename__ = "p7_lignes_facture_fournisseur"
    __table_args__ = (
        UniqueConstraint("id_ligne_facture", "facture_id", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_invoice_line_scope"),
        UniqueConstraint("version_id", "ligne_commande_id", name="uq_p7_invoice_version_order_line"),
        ForeignKeyConstraint(["version_id", "facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_versions_facture_fournisseur.id_version", "p7_versions_facture_fournisseur.facture_id", "p7_versions_facture_fournisseur.organisation_id", "p7_versions_facture_fournisseur.site_id", "p7_versions_facture_fournisseur.fournisseur_id"], name="fk_p7_invoice_line_version_scope"),
        ForeignKeyConstraint(["ligne_commande_id", "organisation_id"], ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"], name="fk_p7_invoice_line_p6_scope"),
        ForeignKeyConstraint(["bon_reception_id", "organisation_id"], ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id"], name="fk_p7_invoice_line_receipt_scope"),
        ForeignKeyConstraint(["ligne_reception_id", "organisation_id", "bon_reception_id"], ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id", "p7_lignes_bon_reception.bon_id"], name="fk_p7_invoice_line_receipt_line_scope"),
        ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p7_invoice_line_currency"),
        CheckConstraint("quantite_payante >= 0 AND quantite_gratuite >= 0 AND (quantite_payante + quantite_gratuite) > 0", name="ck_p7_invoice_line_quantities"),
        CheckConstraint("quantite_commandee_payante_snapshot >= 0 AND quantite_commandee_gratuite_snapshot >= 0 AND quantite_recue_acceptee_payante_snapshot >= 0 AND quantite_recue_acceptee_gratuite_snapshot >= 0", name="ck_p7_invoice_line_comparison_quantities"),
        CheckConstraint("prix_unitaire IS NULL OR prix_unitaire >= 0", name="ck_p7_invoice_line_price"),
        CheckConstraint("montant_ligne IS NULL OR montant_ligne >= 0", name="ck_p7_invoice_line_amount"),
        CheckConstraint("(bon_reception_id IS NULL) = (ligne_reception_id IS NULL)", name="ck_p7_invoice_line_receipt_pair"),
        CheckConstraint("base_prix IN ('HT','TTC','NON_PRECISEE')", name="ck_p7_invoice_line_price_basis"),
        CheckConstraint("length(devise) = 3 AND devise = upper(devise)", name="ck_p7_invoice_line_currency_format"),
        Index("ix_p7_invoice_line_scope", "organisation_id", "site_id", "facture_id"),
        Index("ix_p7_invoice_line_p6", "organisation_id", "ligne_commande_id"),
    )
    id_ligne_facture: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    facture_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    commande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ligne_commande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    bon_reception_id: Mapped[UUID | None] = mapped_column(Uuid)
    ligne_reception_id: Mapped[UUID | None] = mapped_column(Uuid)
    quantite_payante: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_gratuite: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    quantite_commandee_payante_snapshot: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_commandee_gratuite_snapshot: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_recue_acceptee_payante_snapshot: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_recue_acceptee_gratuite_snapshot: Mapped[int] = mapped_column(BigInteger, nullable=False)
    prix_unitaire: Mapped[object | None] = mapped_column(Numeric(20, 4))
    montant_ligne: Mapped[object | None] = mapped_column(Numeric(20, 4))
    devise: Mapped[str] = mapped_column(String(3), nullable=False)
    base_prix: Mapped[str] = mapped_column(String(16), nullable=False)
    description_snapshot: Mapped[str | None] = mapped_column(String(500))


class EvenementFactureFournisseurModel(Base):
    __tablename__ = "p7_evenements_facture_fournisseur"
    __table_args__ = (
        ForeignKeyConstraint(["version_id", "facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_versions_facture_fournisseur.id_version", "p7_versions_facture_fournisseur.facture_id", "p7_versions_facture_fournisseur.organisation_id", "p7_versions_facture_fournisseur.site_id", "p7_versions_facture_fournisseur.fournisseur_id"], name="fk_p7_invoice_event_version_scope"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_invoice_event_actor_org"),
        Index("ix_p7_invoice_event_scope_date", "organisation_id", "site_id", "facture_id", "cree_le"),
    )
    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    facture_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class JustificatifFactureFournisseurModel(Base):
    __tablename__ = "p7_justificatifs_facture_fournisseur"
    __table_args__ = (
        ForeignKeyConstraint(["version_id", "facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_versions_facture_fournisseur.id_version", "p7_versions_facture_fournisseur.facture_id", "p7_versions_facture_fournisseur.organisation_id", "p7_versions_facture_fournisseur.site_id", "p7_versions_facture_fournisseur.fournisseur_id"], name="fk_p7_invoice_evidence_version_scope"),
        ForeignKeyConstraint(["ajoute_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_invoice_evidence_actor_org"),
        CheckConstraint("length(sha256) = 64", name="ck_p7_invoice_evidence_sha256"),
        Index("ix_p7_invoice_evidence_scope", "organisation_id", "site_id", "facture_id"),
    )
    id_justificatif: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    facture_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cle_stockage_prive: Mapped[str] = mapped_column(String(500), nullable=False)
    nom_fichier: Mapped[str] = mapped_column(String(255), nullable=False)
    type_media: Mapped[str] = mapped_column(String(120), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    ajoute_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ajoute_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
