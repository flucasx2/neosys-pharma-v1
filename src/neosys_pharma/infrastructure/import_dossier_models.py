"""Persistance des dossiers P8, de leurs liens P6 et de leur audit append-only."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint,
                        Index, Integer, JSON, String, Text, UniqueConstraint, Uuid, func, text, true)
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class DossierImportModel(Base):
    __tablename__ = "p8_dossiers_import"
    __table_args__ = (
        UniqueConstraint("organisation_id", "reference", name="uq_p8_dossier_org_reference"),
        UniqueConstraint("id_dossier", "organisation_id", "site_id", name="uq_p8_dossier_scope"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p8_dossier_site_org"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_dossier_creator_org"),
        CheckConstraint("statut IN ('BROUILLON','OUVERT','CLOTURE','ANNULE')", name="ck_p8_dossier_status"),
        CheckConstraint("revision > 0", name="ck_p8_dossier_revision"),
        CheckConstraint("date_arrivee_prevue IS NULL OR date_depart_prevue IS NULL OR date_arrivee_prevue >= date_depart_prevue", name="ck_p8_dossier_dates"),
        Index("ix_p8_dossier_org_site_status", "organisation_id", "site_id", "statut", "cree_le"),
        Index("ix_p8_dossier_org", "organisation_id"),
        Index("ix_p8_dossier_site", "site_id"),
    )
    id_dossier: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    reference: Mapped[str] = mapped_column(String(40), nullable=False)
    libelle: Mapped[str] = mapped_column(String(200), nullable=False)
    date_depart_prevue: Mapped[object | None] = mapped_column(Date)
    date_arrivee_prevue: Mapped[object | None] = mapped_column(Date)
    statut: Mapped[str] = mapped_column(String(16), nullable=False, default="BROUILLON", server_default="BROUILLON")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, onupdate=now, server_default=func.now())


class DossierImportCommandeModel(Base):
    __tablename__ = "p8_dossiers_commandes"
    __table_args__ = (
        UniqueConstraint("id_liaison", "organisation_id", name="uq_p8_dossier_order_link_org"),
        UniqueConstraint("dossier_id", "commande_id", name="uq_p8_dossier_order_once"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_dossier_order_idempotency"),
        ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"], ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"], name="fk_p8_link_dossier_scope"),
        ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p8_link_p6_order_org"),
        ForeignKeyConstraint(["ajoute_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_link_actor_org"),
        ForeignKeyConstraint(["retire_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_link_remove_actor_org"),
        CheckConstraint("(actif AND retire_par IS NULL AND retire_le IS NULL AND motif_retrait IS NULL) OR (NOT actif AND retire_par IS NOT NULL AND retire_le IS NOT NULL AND length(trim(motif_retrait)) > 0)", name="ck_p8_link_withdrawal"),
        Index("ix_p8_link_order_org", "organisation_id", "commande_id", "actif"),
        Index("ix_p8_link_org", "organisation_id"),
        Index("ix_p8_link_site", "site_id"),
        Index("ix_p8_link_dossier", "dossier_id"),
        Index("ix_p8_link_command", "commande_id"),
        Index("uq_p8_active_order_link", "organisation_id", "commande_id", unique=True,
              postgresql_where=text("actif = true"), sqlite_where=text("actif = 1")),
    )
    id_liaison: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    commande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ajoute_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ajoute_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
    cle_idempotence: Mapped[str | None] = mapped_column(String(120))
    actif: Mapped[bool] = mapped_column(default=True, server_default=true(), nullable=False)
    retire_par: Mapped[UUID | None] = mapped_column(Uuid)
    retire_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motif_retrait: Mapped[str | None] = mapped_column(Text)


class EvenementDossierImportModel(Base):
    __tablename__ = "p8_evenements_dossier_import"
    __table_args__ = (
        ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"], ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"], name="fk_p8_event_dossier_scope"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_event_actor_org"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_dossier_event_idempotency"),
        CheckConstraint("action IN ('CREATION','MODIFICATION','COMMANDE_RATTACHEE','COMMANDE_RETIRE','STATUT_CHANGE')", name="ck_p8_event_action"),
        Index("ix_p8_event_dossier_date", "organisation_id", "site_id", "dossier_id", "cree_le"),
        Index("ix_p8_event_org", "organisation_id"),
        Index("ix_p8_event_site", "site_id"),
        Index("ix_p8_event_dossier", "dossier_id"),
    )
    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    avant: Mapped[dict | None] = mapped_column(JSON)
    apres: Mapped[dict] = mapped_column(JSON, nullable=False)
    cle_idempotence: Mapped[str | None] = mapped_column(String(120))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
