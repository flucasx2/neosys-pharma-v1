"""Persistence for the L10 supplier sourcing workflow.

This module deliberately contains schema only. It creates no P3 stock movement
and grants no permissions to existing roles.
"""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ConsultationPrixModel(Base):
    __tablename__ = "l10_consultations_prix"
    __table_args__ = (
        UniqueConstraint("id_consultation", "organisation_id", "site_id", name="uq_l10_consultation_scope"),
        UniqueConstraint("organisation_id", "reference", name="uq_l10_consultation_reference"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_l10_consultation_site_org"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_consultation_actor_org"),
        ForeignKeyConstraint(["transmise_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_consultation_transmitter_org"),
        ForeignKeyConstraint(["devise_souhaitee"], ["p1_devises.code"], name="fk_l10_consultation_currency"),
        CheckConstraint("statut IN ('BROUILLON','TRANSMISE','CLOTUREE','ANNULEE')", name="ck_l10_consultation_status"),
        CheckConstraint("mode_approvisionnement IN ('LOCAL','IMPORTATION')", name="ck_l10_consultations_prix_mode_approvisionnement"),
        CheckConstraint("statut <> 'TRANSMISE' OR (transmise_par IS NOT NULL AND transmise_le IS NOT NULL)", name="ck_l10_consultation_transmission_attested"),
        CheckConstraint("revision > 0", name="ck_l10_consultation_revision"),
        CheckConstraint("length(trim(reference)) > 0", name="ck_l10_consultation_reference_nonempty"),
        Index("ix_l10_consultation_org_site_status", "organisation_id", "site_id", "statut"),
    )

    id_consultation: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    reference: Mapped[str] = mapped_column(String(80), nullable=False)
    statut: Mapped[str] = mapped_column(String(16), nullable=False, default="BROUILLON", server_default="BROUILLON")
    mode_approvisionnement: Mapped[str] = mapped_column(String(16), nullable=False, default="LOCAL", server_default="LOCAL")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    date_limite_reponse: Mapped[object | None] = mapped_column(Date)
    devise_souhaitee: Mapped[str | None] = mapped_column(String(3))
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    transmise_par: Mapped[UUID | None] = mapped_column(Uuid)
    transmise_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motif_cloture: Mapped[str | None] = mapped_column(String(1000))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now, server_default=text("now()"))
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now, server_default=text("now()"))


class LigneConsultationPrixModel(Base):
    __tablename__ = "l10_lignes_consultation_prix"
    __table_args__ = (
        UniqueConstraint("id_ligne", "consultation_id", "organisation_id", name="uq_l10_consultation_line_scope"),
        UniqueConstraint("id_ligne", "organisation_id", name="uq_l10_consultation_line_org"),
        UniqueConstraint("id_ligne", "consultation_id", "organisation_id", "produit_id", "conditionnement_id", name="uq_l10_consultation_line_identity"),
        ForeignKeyConstraint(["consultation_id", "organisation_id", "site_id"], ["l10_consultations_prix.id_consultation", "l10_consultations_prix.organisation_id", "l10_consultations_prix.site_id"], name="fk_l10_line_consultation_scope"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_l10_line_product_org"),
        ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_l10_line_pack_product_org"),
        CheckConstraint("quantite_demandee_payante > 0", name="ck_l10_line_need_positive"),
        CheckConstraint("position > 0", name="ck_l10_line_position_positive"),
        CheckConstraint("revision_allocation >= 0", name="ck_l10_line_allocation_revision"),
        Index("ix_l10_line_consultation_order", "organisation_id", "consultation_id", "position"),
        Index("ix_l10_line_product_pack", "organisation_id", "produit_id", "conditionnement_id"),
    )

    id_ligne: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    consultation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    produit_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    quantite_demandee_payante: Mapped[int] = mapped_column(BigInteger, nullable=False)
    revision_allocation: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    designation_interne_snapshot: Mapped[str] = mapped_column(String(300), nullable=False)
    cip_interne_snapshot: Mapped[str | None] = mapped_column(String(100))
    conditionnement_interne_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now, server_default=text("now()"))


class DemandeFournisseurModel(Base):
    __tablename__ = "l10_demandes_fournisseurs"
    __table_args__ = (
        UniqueConstraint("id_demande", "consultation_id", "organisation_id", "site_id", "fournisseur_id", name="uq_l10_supplier_request_scope"),
        UniqueConstraint("consultation_id", "fournisseur_id", name="uq_l10_consultation_supplier"),
        ForeignKeyConstraint(["consultation_id", "organisation_id", "site_id"], ["l10_consultations_prix.id_consultation", "l10_consultations_prix.organisation_id", "l10_consultations_prix.site_id"], name="fk_l10_request_consultation_scope"),
        ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_l10_request_supplier_org"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_request_actor_org"),
        ForeignKeyConstraint(["transmise_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_request_transmitter_org"),
        CheckConstraint("statut IN ('BROUILLON','TRANSMISE','REPONSES_EN_COURS','CLOTUREE','ANNULEE')", name="ck_l10_request_status"),
        CheckConstraint("mode_approvisionnement IN ('LOCAL','IMPORTATION')", name="ck_l10_demandes_fournisseurs_mode_approvisionnement"),
        CheckConstraint("statut NOT IN ('TRANSMISE','REPONSES_EN_COURS') OR (transmise_par IS NOT NULL AND transmise_le IS NOT NULL)", name="ck_l10_request_transmission_attested"),
        CheckConstraint("revision > 0", name="ck_l10_request_revision"),
        Index("ix_l10_request_org_supplier_status", "organisation_id", "fournisseur_id", "statut"),
    )

    id_demande: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    consultation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    statut: Mapped[str] = mapped_column(String(24), nullable=False, default="BROUILLON", server_default="BROUILLON")
    mode_approvisionnement: Mapped[str] = mapped_column(String(16), nullable=False, default="LOCAL", server_default="LOCAL")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    transmise_par: Mapped[UUID | None] = mapped_column(Uuid)
    transmise_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    canal_transmission: Mapped[str | None] = mapped_column(String(40))
    reference_externe: Mapped[str | None] = mapped_column(String(200))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now, server_default=text("now()"))


class VersionProformaFournisseurModel(Base):
    __tablename__ = "l10_versions_proforma_fournisseur"
    __table_args__ = (
        UniqueConstraint("id_version", "demande_id", "consultation_id", "organisation_id", "site_id", "fournisseur_id", name="uq_l10_quote_version_scope"),
        UniqueConstraint("demande_id", "numero_version", name="uq_l10_quote_version_number"),
        ForeignKeyConstraint(["demande_id", "consultation_id", "organisation_id", "site_id", "fournisseur_id"], ["l10_demandes_fournisseurs.id_demande", "l10_demandes_fournisseurs.consultation_id", "l10_demandes_fournisseurs.organisation_id", "l10_demandes_fournisseurs.site_id", "l10_demandes_fournisseurs.fournisseur_id"], name="fk_l10_quote_request_scope"),
        ForeignKeyConstraint(["saisie_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_quote_actor_org"),
        ForeignKeyConstraint(["depose_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_quote_depositor_org"),
        ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_l10_quote_currency"),
        CheckConstraint("statut IN ('BROUILLON','DEPOSEE','REMPLACEE','EXPIREE')", name="ck_l10_quote_version_status"),
        CheckConstraint("mode_approvisionnement IN ('LOCAL','IMPORTATION')", name="ck_l10_versions_proforma_fournisseur_mode_approvisionnement"),
        CheckConstraint("statut <> 'DEPOSEE' OR (depose_par IS NOT NULL AND depose_le IS NOT NULL)", name="ck_l10_quote_deposit_attested"),
        CheckConstraint("numero_version > 0 AND revision > 0", name="ck_l10_quote_version_positive"),
        CheckConstraint("base_prix IN ('HT','TTC','NON_PRECISEE')", name="ck_l10_quote_price_basis"),
        CheckConstraint("length(devise) = 3", name="ck_l10_quote_currency"),
        Index("ix_l10_quote_request_status", "organisation_id", "demande_id", "statut"),
        Index("uq_l10_quote_one_draft", "demande_id", unique=True, postgresql_where=text("statut = 'BROUILLON'"), sqlite_where=text("statut = 'BROUILLON'")),
    )

    id_version: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    demande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    consultation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    numero_version: Mapped[int] = mapped_column(Integer, nullable=False)
    statut: Mapped[str] = mapped_column(String(16), nullable=False, default="BROUILLON", server_default="BROUILLON")
    mode_approvisionnement: Mapped[str] = mapped_column(String(16), nullable=False, default="LOCAL", server_default="LOCAL")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    reference_document: Mapped[str | None] = mapped_column(String(200))
    date_document: Mapped[object | None] = mapped_column(Date)
    recue_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now, server_default=text("now()"))
    valide_jusquau: Mapped[object | None] = mapped_column(Date)
    devise: Mapped[str] = mapped_column(String(3), nullable=False)
    base_prix: Mapped[str] = mapped_column(String(16), nullable=False)
    justification_base_non_precisee: Mapped[str | None] = mapped_column(String(2000))
    saisie_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    depose_par: Mapped[UUID | None] = mapped_column(Uuid)
    depose_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    empreinte_document: Mapped[str | None] = mapped_column(String(64))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now, server_default=text("now()"))


class LigneProformaFournisseurModel(Base):
    __tablename__ = "l10_lignes_proforma_fournisseur"
    __table_args__ = (
        UniqueConstraint("version_id", "ligne_consultation_id", name="uq_l10_quote_line_source"),
        UniqueConstraint("id_ligne_proforma", "version_id", "organisation_id", "ligne_consultation_id", name="uq_l10_quote_line_scope"),
        UniqueConstraint("id_ligne_proforma", "version_id", "organisation_id", "ligne_consultation_id", "produit_id", "conditionnement_id", name="uq_l10_quote_line_identity"),
        ForeignKeyConstraint(["version_id", "demande_id", "consultation_id", "organisation_id", "site_id", "fournisseur_id"], ["l10_versions_proforma_fournisseur.id_version", "l10_versions_proforma_fournisseur.demande_id", "l10_versions_proforma_fournisseur.consultation_id", "l10_versions_proforma_fournisseur.organisation_id", "l10_versions_proforma_fournisseur.site_id", "l10_versions_proforma_fournisseur.fournisseur_id"], name="fk_l10_quote_line_version_scope"),
        ForeignKeyConstraint(["ligne_consultation_id", "consultation_id", "organisation_id", "produit_id", "conditionnement_id"], ["l10_lignes_consultation_prix.id_ligne", "l10_lignes_consultation_prix.consultation_id", "l10_lignes_consultation_prix.organisation_id", "l10_lignes_consultation_prix.produit_id", "l10_lignes_consultation_prix.conditionnement_id"], name="fk_l10_quote_line_consultation_scope"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_l10_quote_line_product_org"),
        ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_l10_quote_line_pack_product_org"),
        CheckConstraint("quantite_payante_proposee >= 0 AND quantite_gratuite_proposee >= 0", name="ck_l10_quote_line_quantities"),
        CheckConstraint("prix_unitaire IS NULL OR prix_unitaire >= 0", name="ck_l10_quote_line_price_nonnegative"),
        CheckConstraint("quantite_payante_proposee = 0 OR prix_unitaire IS NOT NULL", name="ck_l10_quote_line_paid_price_required"),
        CheckConstraint("quantite_demandee_payante_snapshot > 0", name="ck_l10_quote_line_need_snapshot"),
        CheckConstraint("provenance_observation IN ('P6_ASSOCIATION','P6_ORDER_SNAPSHOT','DOCUMENT_SAISI')", name="ck_l10_quote_line_provenance"),
        Index("ix_l10_quote_line_supplier_sku", "organisation_id", "fournisseur_id", "reference_fournisseur"),
    )

    id_ligne_proforma: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    demande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    consultation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ligne_consultation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    produit_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cip_fournisseur: Mapped[str | None] = mapped_column(String(100))
    reference_fournisseur: Mapped[str | None] = mapped_column(String(200))
    designation_fournisseur: Mapped[str | None] = mapped_column(String(300))
    conditionnement_fournisseur: Mapped[str | None] = mapped_column(String(200))
    quantite_demandee_payante_snapshot: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_payante_proposee: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_gratuite_proposee: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    prix_unitaire: Mapped[object | None] = mapped_column(Numeric(18, 6))
    provenance_observation: Mapped[str] = mapped_column(String(24), nullable=False, default="DOCUMENT_SAISI", server_default="DOCUMENT_SAISI")
    observations: Mapped[str | None] = mapped_column(Text)
    justification: Mapped[str | None] = mapped_column(String(2000))


class DecisionProformaModel(Base):
    __tablename__ = "l10_decisions_proforma"
    __table_args__ = (
        UniqueConstraint("version_id", name="uq_l10_decision_version"),
        UniqueConstraint("id_decision", "organisation_id", "site_id", "fournisseur_id", "version_id", name="uq_l10_decision_scope"),
        UniqueConstraint("id_decision", "version_id", "organisation_id", name="uq_l10_decision_version_org"),
        UniqueConstraint("id_decision", "site_id", "fournisseur_id", "organisation_id", name="uq_l10_decision_p6_scope"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_l10_decision_idempotency"),
        ForeignKeyConstraint(["version_id", "demande_id", "consultation_id", "organisation_id", "site_id", "fournisseur_id"], ["l10_versions_proforma_fournisseur.id_version", "l10_versions_proforma_fournisseur.demande_id", "l10_versions_proforma_fournisseur.consultation_id", "l10_versions_proforma_fournisseur.organisation_id", "l10_versions_proforma_fournisseur.site_id", "l10_versions_proforma_fournisseur.fournisseur_id"], name="fk_l10_decision_version_scope"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_decision_actor_org"),
        ForeignKeyConstraint(["annulee_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_decision_cancel_actor_org"),
        CheckConstraint("resultat IN ('ACCEPTEE','ACCEPTEE_PARTIELLEMENT','REFUSEE','ANNULEE')", name="ck_l10_decision_result"),
        CheckConstraint("mode_approvisionnement IN ('LOCAL','IMPORTATION')", name="ck_l10_decisions_proforma_mode_approvisionnement"),
        CheckConstraint("resultat <> 'ANNULEE' OR (annulee_par IS NOT NULL AND motif_annulation IS NOT NULL)", name="ck_l10_decision_cancel_reason"),
        Index("ix_l10_decision_org_supplier_date", "organisation_id", "fournisseur_id", "decidee_le"),
    )

    id_decision: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    demande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    consultation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    resultat: Mapped[str] = mapped_column(String(24), nullable=False)
    mode_approvisionnement: Mapped[str] = mapped_column(String(16), nullable=False, default="LOCAL", server_default="LOCAL")
    revision_version_attendue: Mapped[int] = mapped_column(Integer, nullable=False)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    empreinte_requete: Mapped[str] = mapped_column(String(64), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    decidee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now, server_default=text("now()"))
    annulee_par: Mapped[UUID | None] = mapped_column(Uuid)
    annulee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motif_annulation: Mapped[str | None] = mapped_column(String(2000))
    justification_base_non_precisee: Mapped[str | None] = mapped_column(String(2000))


class LigneDecisionProformaModel(Base):
    __tablename__ = "l10_lignes_decision_proforma"
    __table_args__ = (
        UniqueConstraint("decision_id", "ligne_proforma_id", name="uq_l10_decision_line_once"),
        UniqueConstraint("id_ligne_decision", "decision_id", "version_id", "organisation_id", "ligne_consultation_id", "produit_id", "conditionnement_id", name="uq_l10_decision_line_scope"),
        UniqueConstraint("id_ligne_decision", "decision_id", "organisation_id", "ligne_consultation_id", name="uq_l10_decision_line_allocation_scope"),
        UniqueConstraint("id_ligne_decision", "decision_id", "organisation_id", "produit_id", "conditionnement_id", name="uq_l10_decision_line_p6_scope"),
        ForeignKeyConstraint(["decision_id", "version_id", "organisation_id"], ["l10_decisions_proforma.id_decision", "l10_decisions_proforma.version_id", "l10_decisions_proforma.organisation_id"], name="fk_l10_decision_line_decision_scope"),
        ForeignKeyConstraint(["ligne_proforma_id", "version_id", "organisation_id", "ligne_consultation_id", "produit_id", "conditionnement_id"], ["l10_lignes_proforma_fournisseur.id_ligne_proforma", "l10_lignes_proforma_fournisseur.version_id", "l10_lignes_proforma_fournisseur.organisation_id", "l10_lignes_proforma_fournisseur.ligne_consultation_id", "l10_lignes_proforma_fournisseur.produit_id", "l10_lignes_proforma_fournisseur.conditionnement_id"], name="fk_l10_decision_line_quote_scope"),
        CheckConstraint("quantite_payante_acceptee >= 0 AND quantite_gratuite_acceptee >= 0", name="ck_l10_decision_line_quantities"),
        CheckConstraint("resultat_ligne IN ('ACCEPTEE','PARTIELLEMENT_ACCEPTEE','REFUSEE')", name="ck_l10_decision_line_result"),
        Index("ix_l10_decision_line_source", "organisation_id", "ligne_consultation_id"),
    )

    id_ligne_decision: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    decision_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ligne_proforma_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ligne_consultation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    produit_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    resultat_ligne: Mapped[str] = mapped_column(String(24), nullable=False)
    quantite_payante_acceptee: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    quantite_gratuite_acceptee: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    justification: Mapped[str | None] = mapped_column(String(2000))


class AllocationBesoinModel(Base):
    __tablename__ = "l10_allocations_besoin"
    __table_args__ = (
        UniqueConstraint("decision_line_id", name="uq_l10_allocation_decision_line"),
        UniqueConstraint("id_allocation", "organisation_id", "decision_id", "ligne_consultation_id", name="uq_l10_allocation_scope"),
        ForeignKeyConstraint(["decision_line_id", "decision_id", "organisation_id", "ligne_consultation_id"], ["l10_lignes_decision_proforma.id_ligne_decision", "l10_lignes_decision_proforma.decision_id", "l10_lignes_decision_proforma.organisation_id", "l10_lignes_decision_proforma.ligne_consultation_id"], name="fk_l10_allocation_decision_line_scope"),
        ForeignKeyConstraint(["ligne_consultation_id", "organisation_id"], ["l10_lignes_consultation_prix.id_ligne", "l10_lignes_consultation_prix.organisation_id"], name="fk_l10_allocation_consultation_line_org"),
        CheckConstraint("quantite_payante_allouee >= 0 AND quantite_gratuite_allouee >= 0", name="ck_l10_allocation_qty_nonnegative"),
        CheckConstraint("quantite_payante_recue >= 0 AND quantite_payante_liberee >= 0 AND quantite_payante_recue + quantite_payante_liberee <= quantite_payante_allouee", name="ck_l10_allocation_paid_conservation"),
        CheckConstraint("quantite_gratuite_recue >= 0 AND quantite_gratuite_liberee >= 0 AND quantite_gratuite_recue + quantite_gratuite_liberee <= quantite_gratuite_allouee", name="ck_l10_allocation_free_conservation"),
        CheckConstraint("statut IN ('RESERVEE','COMMANDEE','TRANSMISE','CLOTUREE','LIBEREE')", name="ck_l10_allocation_status"),
        CheckConstraint("statut <> 'LIBEREE' OR (quantite_payante_recue + quantite_payante_liberee = quantite_payante_allouee AND quantite_gratuite_recue + quantite_gratuite_liberee = quantite_gratuite_allouee)", name="ck_l10_allocation_fully_released"),
        CheckConstraint("statut <> 'CLOTUREE' OR (quantite_payante_recue + quantite_payante_liberee = quantite_payante_allouee AND quantite_gratuite_recue + quantite_gratuite_liberee = quantite_gratuite_allouee)", name="ck_l10_allocation_closed_no_expected"),
        Index("ix_l10_allocation_active_quota", "organisation_id", "ligne_consultation_id", "statut"),
    )

    id_allocation: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    decision_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    decision_line_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ligne_consultation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    quantite_payante_allouee: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_gratuite_allouee: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    quantite_payante_recue: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    quantite_gratuite_recue: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    quantite_payante_liberee: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    quantite_gratuite_liberee: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    statut: Mapped[str] = mapped_column(String(16), nullable=False, default="RESERVEE", server_default="RESERVEE")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now, server_default=text("now()"))

    @property
    def quantite_payante_attendue(self) -> int:
        return self.quantite_payante_allouee - self.quantite_payante_recue - self.quantite_payante_liberee

    @property
    def quantite_payante_comptee_dans_besoin(self) -> int:
        # A received unit remains consumed from the shared requirement.
        return self.quantite_payante_allouee - self.quantite_payante_liberee


class PieceJustificativeProformaModel(Base):
    __tablename__ = "l10_pieces_justificatives_proforma"
    __table_args__ = (
        UniqueConstraint("version_id", "sha256", name="uq_l10_quote_evidence_hash"),
        UniqueConstraint("id_piece", "version_id", "organisation_id", name="uq_l10_quote_evidence_scope"),
        ForeignKeyConstraint(["version_id", "demande_id", "consultation_id", "organisation_id", "site_id", "fournisseur_id"], ["l10_versions_proforma_fournisseur.id_version", "l10_versions_proforma_fournisseur.demande_id", "l10_versions_proforma_fournisseur.consultation_id", "l10_versions_proforma_fournisseur.organisation_id", "l10_versions_proforma_fournisseur.site_id", "l10_versions_proforma_fournisseur.fournisseur_id"], name="fk_l10_evidence_version_scope"),
        ForeignKeyConstraint(["deposee_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_evidence_actor_org"),
        CheckConstraint("length(sha256) = 64", name="ck_l10_evidence_sha256"),
        CheckConstraint("taille_octets > 0 AND taille_octets <= 20971520", name="ck_l10_evidence_size"),
        CheckConstraint("media_type IN ('application/pdf','image/jpeg','image/png')", name="ck_l10_evidence_media"),
        CheckConstraint("length(trim(cle_stockage_prive)) > 0", name="ck_l10_evidence_storage_key"),
        Index("ix_l10_evidence_version", "organisation_id", "version_id"),
    )

    id_piece: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    demande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    consultation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    media_type: Mapped[str] = mapped_column(String(80), nullable=False)
    taille_octets: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cle_stockage_prive: Mapped[str] = mapped_column(String(500), nullable=False)
    deposee_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    deposee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now, server_default=text("now()"))


class EvenementApprovisionnementModel(Base):
    __tablename__ = "l10_evenements_approvisionnement"
    __table_args__ = (
        UniqueConstraint("organisation_id", "operation", "cle_idempotence", name="uq_l10_event_idempotency"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_event_actor_org"),
        CheckConstraint("length(trim(operation)) > 0 AND length(trim(cle_idempotence)) > 0", name="ck_l10_event_key_nonempty"),
        CheckConstraint("length(empreinte_requete) = 64", name="ck_l10_event_fingerprint"),
        Index("ix_l10_event_aggregate", "organisation_id", "type_agregat", "id_agregat", "cree_le"),
    )

    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    type_agregat: Mapped[str] = mapped_column(String(40), nullable=False)
    id_agregat: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    operation: Mapped[str] = mapped_column(String(60), nullable=False)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    empreinte_requete: Mapped[str] = mapped_column(String(64), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    revision_avant: Mapped[int | None] = mapped_column(Integer)
    revision_apres: Mapped[int | None] = mapped_column(Integer)
    avant: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    apres: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now, server_default=text("now()"))
