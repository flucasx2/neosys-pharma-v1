"""Persistance additive des expéditions P8 et affectations de lignes P6."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (BigInteger, CheckConstraint, Date, DateTime, ForeignKey,
                        ForeignKeyConstraint, Index, Integer, JSON, String,
                        Text, UniqueConstraint, Uuid, func)
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class ExpeditionImportModel(Base):
    __tablename__ = "p8_expeditions_import"
    __table_args__ = (
        UniqueConstraint("organisation_id", "reference", name="uq_p8_expedition_org_reference"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_expedition_idempotency"),
        UniqueConstraint("id_expedition", "organisation_id", "site_id", "dossier_id", name="uq_p8_expedition_scope"),
        ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"],
                             ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"],
                             name="fk_p8_expedition_dossier_scope"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                             name="fk_p8_expedition_creator_org"),
        ForeignKeyConstraint(["modifie_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                             name="fk_p8_expedition_modifier_org"),
        CheckConstraint("mode_transport IN ('AERIEN','MARITIME')", name="ck_p8_expedition_transport"),
        CheckConstraint("statut IN ('BROUILLON','EXPEDIEE','EN_TRANSIT','ARRIVEE','CLOTURE','ANNULEE')", name="ck_p8_expedition_status"),
        CheckConstraint("revision > 0", name="ck_p8_expedition_revision"),
        CheckConstraint("length(trim(reference)) > 0 AND length(trim(transporteur)) > 0", name="ck_p8_expedition_required_text"),
        CheckConstraint("date_arrivee_prevue IS NULL OR date_depart_prevue IS NULL OR date_arrivee_prevue >= date_depart_prevue", name="ck_p8_expedition_planned_dates"),
        Index("ix_p8_expedition_org_site_dossier_status", "organisation_id", "site_id", "dossier_id", "statut"),
        Index("ix_p8_expedition_dossier", "dossier_id"),
    )
    id_expedition: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    reference: Mapped[str] = mapped_column(String(80), nullable=False)
    mode_transport: Mapped[str] = mapped_column(String(12), nullable=False)
    transporteur: Mapped[str] = mapped_column(String(200), nullable=False)
    reference_transport: Mapped[str | None] = mapped_column(String(200))
    origine: Mapped[str | None] = mapped_column(String(200))
    destination: Mapped[str | None] = mapped_column(String(200))
    date_depart_prevue: Mapped[object | None] = mapped_column(Date)
    date_depart_reelle: Mapped[object | None] = mapped_column(Date)
    date_arrivee_prevue: Mapped[object | None] = mapped_column(Date)
    date_arrivee_reelle: Mapped[object | None] = mapped_column(Date)
    statut: Mapped[str] = mapped_column(String(16), nullable=False, default="BROUILLON", server_default="BROUILLON")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    cle_idempotence: Mapped[str | None] = mapped_column(String(120))
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    modifie_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, onupdate=now, server_default=func.now())


class AffectationExpeditionModel(Base):
    __tablename__ = "p8_affectations_expedition"
    __table_args__ = (
        UniqueConstraint("id_affectation", "organisation_id", name="uq_p8_affectation_org"),
        UniqueConstraint("expedition_id", "ligne_commande_id", name="uq_p8_expedition_order_line"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_affectation_idempotency"),
        ForeignKeyConstraint(["expedition_id", "organisation_id", "site_id", "dossier_id"],
                             ["p8_expeditions_import.id_expedition", "p8_expeditions_import.organisation_id", "p8_expeditions_import.site_id", "p8_expeditions_import.dossier_id"],
                             name="fk_p8_allocation_expedition_scope"),
        ForeignKeyConstraint(["dossier_liaison_id", "organisation_id"],
                             ["p8_dossiers_commandes.id_liaison", "p8_dossiers_commandes.organisation_id"],
                             name="fk_p8_allocation_dossier_order_link"),
        ForeignKeyConstraint(["commande_id", "organisation_id"],
                             ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"],
                             name="fk_p8_allocation_p6_order"),
        ForeignKeyConstraint(["ligne_commande_id", "organisation_id"],
                             ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"],
                             name="fk_p8_allocation_p6_line"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                             name="fk_p8_allocation_actor_org"),
        CheckConstraint("quantite_payante >= 0 AND quantite_gratuite >= 0 AND quantite_payante + quantite_gratuite > 0", name="ck_p8_allocation_quantities"),
        Index("ix_p8_allocation_org_line", "organisation_id", "ligne_commande_id"),
        Index("ix_p8_allocation_expedition", "organisation_id", "site_id", "expedition_id"),
        Index("ix_p8_allocation_order", "organisation_id", "commande_id"),
        Index("ix_p8_allocation_link", "organisation_id", "dossier_liaison_id"),
    )
    id_affectation: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    expedition_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_liaison_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    commande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ligne_commande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    quantite_payante: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    quantite_gratuite: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    cle_idempotence: Mapped[str | None] = mapped_column(String(120))
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, onupdate=now, server_default=func.now())


class EvenementExpeditionImportModel(Base):
    __tablename__ = "p8_evenements_expedition_import"
    __table_args__ = (
        ForeignKeyConstraint(["expedition_id", "organisation_id", "site_id", "dossier_id"],
                             ["p8_expeditions_import.id_expedition", "p8_expeditions_import.organisation_id", "p8_expeditions_import.site_id", "p8_expeditions_import.dossier_id"],
                             name="fk_p8_expedition_event_scope"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                             name="fk_p8_expedition_event_actor_org"),
        CheckConstraint("action IN ('CREATION','MODIFICATION','AFFECTATION_AJOUTEE','AFFECTATION_MODIFIEE','STATUT_CHANGE')", name="ck_p8_expedition_event_action"),
        Index("ix_p8_expedition_event_scope_date", "organisation_id", "site_id", "dossier_id", "expedition_id", "cree_le"),
    )
    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    expedition_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    avant: Mapped[dict | None] = mapped_column(JSON)
    apres: Mapped[dict] = mapped_column(JSON, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
