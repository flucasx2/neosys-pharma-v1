"""Append-only audit for explicit P2 product and packaging qualification."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, JSON, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


class QualificationCatalogueAuditModel(Base):
    __tablename__ = "catalogue_qualification_audits"
    __table_args__ = (
        CheckConstraint(
            "(ressource = 'PRODUIT' AND produit_id IS NOT NULL AND conditionnement_id IS NULL) OR "
            "(ressource = 'CONDITIONNEMENT' AND produit_id IS NULL AND conditionnement_id IS NOT NULL)",
            name="ck_catalogue_qualification_ressource",
        ),
        CheckConstraint(
            "etat_precedent IN ('A_QUALIFIER','PRET_A_VALIDER','QUALIFIE','A_REQUALIFIER') AND "
            "nouvel_etat IN ('A_QUALIFIER','PRET_A_VALIDER','QUALIFIE','A_REQUALIFIER')",
            name="ck_catalogue_qualification_states",
        ),
        CheckConstraint("version_ressource > 0", name="ck_catalogue_qualification_version"),
        ForeignKeyConstraint(
            ["produit_id", "organisation_id"],
            ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"],
            name="fk_catalogue_qualification_produit_org",
        ),
        ForeignKeyConstraint(
            ["conditionnement_id", "organisation_id"],
            ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.organisation_id"],
            name="fk_catalogue_qualification_conditionnement_org",
        ),
        ForeignKeyConstraint(
            ["acteur_id", "organisation_id"],
            ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
            name="fk_catalogue_qualification_acteur_org",
        ),
        UniqueConstraint("id_evenement", "organisation_id", name="uq_catalogue_qualification_event_org"),
    )

    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False, index=True)
    ressource: Mapped[str] = mapped_column(String(24), nullable=False)
    produit_id: Mapped[UUID | None] = mapped_column(Uuid, index=True)
    conditionnement_id: Mapped[UUID | None] = mapped_column(Uuid, index=True)
    version_ressource: Mapped[int] = mapped_column(nullable=False)
    empreinte: Mapped[str] = mapped_column(String(64), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    horodate_serveur: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    etat_precedent: Mapped[str] = mapped_column(String(24), nullable=False)
    nouvel_etat: Mapped[str] = mapped_column(String(24), nullable=False)
    motifs: Mapped[list] = mapped_column(JSON, nullable=False)
    criteres: Mapped[dict] = mapped_column(JSON, nullable=False)
