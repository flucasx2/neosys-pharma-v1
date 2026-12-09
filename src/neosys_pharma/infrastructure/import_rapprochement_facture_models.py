"""Rapprochements financiers P8 vers les versions immuables de factures P7."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint,
                        Index, Numeric, String, UniqueConstraint, Uuid, func)
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class AffectationPaiementFactureModel(Base):
    __tablename__ = "p8_affectations_paiement_facture"
    __table_args__ = (
        UniqueConstraint("id_affectation_facture", "organisation_id", "site_id", "dossier_id", "fournisseur_id", name="uq_p8_payment_invoice_allocation_scope"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_payment_invoice_allocation_idempotency"),
        ForeignKeyConstraint(["paiement_id", "organisation_id", "site_id", "dossier_id", "fournisseur_id"],
            ["p8_paiements_import.id_paiement", "p8_paiements_import.organisation_id", "p8_paiements_import.site_id", "p8_paiements_import.dossier_id", "p8_paiements_import.fournisseur_id"], name="fk_p8_payment_invoice_payment_scope"),
        ForeignKeyConstraint(["facture_id", "organisation_id", "site_id", "fournisseur_id"],
            ["p7_factures_fournisseur.id_facture", "p7_factures_fournisseur.organisation_id", "p7_factures_fournisseur.site_id", "p7_factures_fournisseur.fournisseur_id"], name="fk_p8_payment_invoice_invoice_scope"),
        ForeignKeyConstraint(["version_facture_id", "facture_id", "organisation_id", "site_id", "fournisseur_id"],
            ["p7_versions_facture_fournisseur.id_version", "p7_versions_facture_fournisseur.facture_id", "p7_versions_facture_fournisseur.organisation_id", "p7_versions_facture_fournisseur.site_id", "p7_versions_facture_fournisseur.fournisseur_id"], name="fk_p8_payment_invoice_version_scope"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_invoice_creator_org"),
        ForeignKeyConstraint(["annule_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_invoice_canceller_org"),
        ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p8_payment_invoice_currency"),
        CheckConstraint("montant > 0", name="ck_p8_payment_invoice_amount_positive"),
        CheckConstraint("length(devise) = 3 AND devise = upper(devise)", name="ck_p8_payment_invoice_currency_format"),
        CheckConstraint("statut IN ('ACTIVE','ANNULEE')", name="ck_p8_payment_invoice_status"),
        CheckConstraint("length(trim(cle_idempotence)) > 0", name="ck_p8_payment_invoice_idempotency"),
        CheckConstraint("(statut = 'ACTIVE' AND annule_par IS NULL AND annule_le IS NULL AND motif_annulation IS NULL) OR (statut = 'ANNULEE' AND annule_par IS NOT NULL AND annule_le IS NOT NULL AND length(trim(coalesce(motif_annulation, ''))) > 0)", name="ck_p8_payment_invoice_cancel"),
        Index("ix_p8_payment_invoice_payment", "organisation_id", "paiement_id", "statut"),
        Index("ix_p8_payment_invoice_invoice", "organisation_id", "facture_id", "version_facture_id", "statut"),
    )
    id_affectation_facture: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    paiement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    facture_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    version_facture_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    montant: Mapped[object] = mapped_column(Numeric(20, 4), nullable=False)
    devise: Mapped[str] = mapped_column(String(3), nullable=False)
    statut: Mapped[str] = mapped_column(String(12), nullable=False, default="ACTIVE", server_default="ACTIVE")
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
    annule_par: Mapped[UUID | None] = mapped_column(Uuid)
    annule_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motif_annulation: Mapped[str | None] = mapped_column(String(2000))
